"""Single entry point for all LLM access.

Agent code depends only on ``StructuredLLM`` (``LLMClient`` in production). Provider
SDKs are imported here and nowhere else, so switching Gemini to Ollama is a change
of ``LLM_PROVIDER`` in the environment.
"""

from __future__ import annotations

import threading
from typing import Any, Protocol, TypeVar

import json_repair
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError
from tenacity import (
    RetryError,
    Retrying,
    retry_if_exception,
    retry_if_not_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from backend.agents.budget import BudgetExceeded, ExecutionBudget
from backend.core.config import Settings, get_settings
from backend.core.exceptions import CareAIError, ConfigurationError
from backend.observability.logging import get_logger

logger = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

# gemini-3.1-flash-lite verified working with this project's key and structured output.
DEFAULT_MODELS = {"gemini": "gemini-3.1-flash-lite", "ollama": "qwen2.5"}


class LLMUnavailable(CareAIError):
    """The LLM could not produce a valid answer. Callers use a deterministic fallback."""


class StructuredLLM(Protocol):
    """What agents need from an LLM: schema-constrained output under a budget."""

    def structured(
        self, schema: type[T], system: str, user: str, budget: ExecutionBudget, agent: str
    ) -> T: ...


def default_model(provider: str) -> str:
    return DEFAULT_MODELS[provider]


def build_chat_model(settings: Settings | None = None) -> BaseChatModel:
    """Create the provider chat model selected by ``LLM_PROVIDER``."""
    settings = settings or get_settings()
    model = settings.llm_model or default_model(settings.llm_provider)

    if settings.llm_provider == "gemini":
        key = settings.google_api_key.get_secret_value()
        if not key:
            raise ConfigurationError("GEMINI_API_KEY is not set")
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=model,
            api_key=key,
            temperature=settings.llm_temperature,
            max_retries=0,  # retries are handled by LLMClient so they are budgeted
            timeout=60,
        )

    if settings.llm_provider == "ollama":
        try:
            from langchain_ollama import ChatOllama
        except ImportError as exc:
            raise ConfigurationError(
                "LLM_PROVIDER=ollama requires 'pip install langchain-ollama'"
            ) from exc
        return ChatOllama(
            model=model, base_url=settings.ollama_base_url, temperature=settings.llm_temperature
        )

    raise ConfigurationError(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")


_PERMANENT_MARKERS = ("NotFound", "PermissionDenied", "Unauthenticated", "InvalidArgument", "BadRequest")


def _is_transient(exc: BaseException) -> bool:
    """Retry timeouts, rate limits, 5xx and unparseable output. Do not retry errors
    that will fail identically again (wrong model name, bad key, invalid request)."""
    if isinstance(exc, ConfigurationError):
        return False
    return not any(marker in type(exc).__name__ for marker in _PERMANENT_MARKERS)


def _total_tokens(raw: Any) -> int:
    usage = getattr(raw, "usage_metadata", None) or {}
    return int(usage.get("total_tokens") or 0)


class LLMClient:
    """Schema-constrained LLM calls with retries, repair fallback and budget accounting."""

    def __init__(
        self,
        chat_model: BaseChatModel | None = None,
        settings: Settings | None = None,
        retry_wait_seconds: float = 1.0,
    ) -> None:
        self.settings = settings or get_settings()
        self._chat_model = chat_model
        self._retry_wait = retry_wait_seconds
        self._lock = threading.Lock()

    @property
    def chat_model(self) -> BaseChatModel:
        with self._lock:
            if self._chat_model is None:
                self._chat_model = build_chat_model(self.settings)
            return self._chat_model

    def structured(
        self, schema: type[T], system: str, user: str, budget: ExecutionBudget, agent: str
    ) -> T:
        """Return a validated ``schema`` instance. Raises ``BudgetExceeded`` when a limit
        is hit and ``LLMUnavailable`` after retries are exhausted."""
        retrying = Retrying(
            stop=stop_after_attempt(max(1, self.settings.llm_max_retries)),
            wait=wait_exponential(multiplier=self._retry_wait, max=8),
            retry=retry_if_not_exception_type(BudgetExceeded) & retry_if_exception(_is_transient),
            reraise=False,
        )
        try:
            for attempt in retrying:
                with attempt:
                    return self._call(schema, system, user, budget, agent)
        except RetryError as exc:
            cause = exc.last_attempt.exception()
            logger.warning("llm_failed", agent=agent, error=type(cause).__name__)
            raise LLMUnavailable(f"LLM call failed for {agent}: {type(cause).__name__}") from cause
        except BudgetExceeded:
            raise
        except ConfigurationError as exc:  # e.g. missing API key: degrade, do not crash
            logger.error("llm_misconfigured", agent=agent, error=str(exc))
            raise LLMUnavailable(f"LLM is not configured: {exc}") from exc
        raise LLMUnavailable("LLM call produced no result")  # pragma: no cover

    def _call(
        self, schema: type[T], system: str, user: str, budget: ExecutionBudget, agent: str
    ) -> T:
        budget.check_llm()  # every attempt spends from the budget, including retries
        runnable = self.chat_model.with_structured_output(schema, include_raw=True)
        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        try:
            result = runnable.invoke(messages)
        except Exception:
            budget.record_llm_call()
            raise
        budget.record_llm_call(_total_tokens(result.get("raw")))

        parsed = result.get("parsed")
        if isinstance(parsed, schema):
            return parsed
        # The provider returned text instead of valid structured output: repair it.
        raw_text = getattr(result.get("raw"), "content", "")
        if isinstance(raw_text, list):
            raw_text = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in raw_text)
        try:
            return schema.model_validate(json_repair.loads(raw_text))
        except (ValidationError, ValueError, TypeError) as exc:
            raise ValueError(f"Unparseable structured output for {agent}") from exc


_client: StructuredLLM | None = None
_client_lock = threading.Lock()


def get_llm_client() -> StructuredLLM:
    global _client
    with _client_lock:
        if _client is None:
            _client = LLMClient()
        return _client


def set_llm_client(client: StructuredLLM | None) -> None:
    """Override the process-wide client (tests). ``None`` resets to the default."""
    global _client
    with _client_lock:
        _client = client
