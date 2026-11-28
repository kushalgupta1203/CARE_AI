"""Unit tests for budget accounting and the LLM client (fake chat model, no network)."""

from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel

from backend.agents.budget import BudgetExceeded, ExecutionBudget
from backend.agents.llm_factory import LLMClient, LLMUnavailable, build_chat_model
from backend.core.config import Settings
from backend.core.exceptions import ConfigurationError


class Answer(BaseModel):
    label: str
    score: float


class FakeChat:
    """Stands in for a LangChain chat model; replays scripted ``with_structured_output`` results."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls = 0

    def with_structured_output(self, schema, include_raw=False):
        return self

    def invoke(self, _messages):
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, LLM_MAX_RETRIES=3, **kw)


def _budget(**kw: Any) -> ExecutionBudget:
    return ExecutionBudget(
        max_iterations=kw.get("max_iterations", 10),
        max_llm_calls=kw.get("max_llm_calls", 10),
        max_tokens=kw.get("max_tokens", 1000),
        max_seconds=kw.get("max_seconds", 100),
    )


def _client(script: list[Any]) -> tuple[LLMClient, FakeChat]:
    chat = FakeChat(script)
    return LLMClient(chat_model=chat, settings=_settings(), retry_wait_seconds=0), chat


def _ok(label="a", tokens=10) -> dict:
    raw = AIMessage(content="", usage_metadata={"input_tokens": 5, "output_tokens": 5, "total_tokens": tokens})
    return {"raw": raw, "parsed": Answer(label=label, score=0.5), "parsing_error": None}


def test_structured_success_records_usage():
    client, _ = _client([_ok("x", 42)])
    b = _budget()
    out = client.structured(Answer, "sys", "user", b, "test")
    assert out.label == "x" and b.llm_calls == 1 and b.tokens == 42


def test_retries_transient_failure_then_succeeds():
    client, chat = _client([RuntimeError("503"), RuntimeError("503"), _ok()])
    b = _budget()
    assert client.structured(Answer, "s", "u", b, "t").label == "a"
    assert chat.calls == 3 and b.llm_calls == 3  # retries are budgeted


def test_gives_up_after_max_retries():
    client, chat = _client([RuntimeError("down")] * 3)
    with pytest.raises(LLMUnavailable):
        client.structured(Answer, "s", "u", _budget(), "t")
    assert chat.calls == 3


def test_repairs_malformed_json_text():
    raw = AIMessage(content='```json\n{"label": "fixed", "score": 0.9,}\n```')
    client, _ = _client([{"raw": raw, "parsed": None, "parsing_error": ValueError("bad")}])
    assert client.structured(Answer, "s", "u", _budget(), "t").label == "fixed"


def test_unrepairable_output_becomes_unavailable():
    raw = AIMessage(content="I cannot help")
    bad = {"raw": raw, "parsed": None, "parsing_error": ValueError("bad")}
    client, _ = _client([bad, bad, bad])
    with pytest.raises(LLMUnavailable):
        client.structured(Answer, "s", "u", _budget(), "t")


def test_llm_call_limit_stops_retries():
    client, chat = _client([RuntimeError("x"), RuntimeError("x"), _ok()])
    with pytest.raises(BudgetExceeded):
        client.structured(Answer, "s", "u", _budget(max_llm_calls=1), "t")
    assert chat.calls == 1


def test_budget_limits():
    b = _budget(max_iterations=2, max_tokens=10, max_seconds=5)
    b.step()
    b.step()
    with pytest.raises(BudgetExceeded) as e:
        b.step()
    assert e.value.limit == "iterations"
    b2 = _budget(max_tokens=10)
    b2.record_llm_call(10)
    with pytest.raises(BudgetExceeded):
        b2.check()
    b3 = _budget(max_seconds=5)
    b3.add_time(6)
    with pytest.raises(BudgetExceeded):
        b3.check()


def test_budget_roundtrip_dict():
    b = _budget()
    b.step()
    b.record_llm_call(7)
    assert ExecutionBudget.from_dict(b.to_dict()) == b


def test_factory_requires_key_and_known_provider(monkeypatch):
    with pytest.raises(ConfigurationError):
        build_chat_model(_settings(LLM_PROVIDER="gemini", GEMINI_API_KEY=""))
    with pytest.raises(ConfigurationError):
        build_chat_model(_settings(LLM_PROVIDER="ollama"))  # langchain-ollama not installed
