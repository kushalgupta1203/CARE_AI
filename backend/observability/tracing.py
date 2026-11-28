"""LangSmith tracing with PII redaction, and optional OpenTelemetry for FastAPI.

LangSmith is attached per run as an explicit callback (not via global env vars), so it is
off unless ``LANGSMITH_TRACING=true`` and a key is configured, and every payload sent
is redacted first.
"""

from __future__ import annotations

import re
from typing import Any

from backend.core.config import Settings, get_settings
from backend.observability.logging import get_logger

logger = get_logger(__name__)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
_LONG_NUMBER = re.compile(r"\b\d{12,19}\b")  # card-like numbers
_SECRET_KEYS = {"password", "token", "access_token", "refresh_token", "api_key", "authorization",
                "password_hash", "secret"}


def redact_text(text: str) -> str:
    text = _EMAIL.sub("[email]", text)
    text = _LONG_NUMBER.sub("[number]", text)
    return _PHONE.sub("[phone]", text)


def redact_payload(value: Any) -> Any:
    """Recursively mask PII in strings and drop secret-looking keys."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            k: "[redacted]" if str(k).lower() in _SECRET_KEYS else redact_payload(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact_payload(v) for v in value]
    return value


def langsmith_enabled(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.langsmith_tracing and s.langsmith_api_key.get_secret_value())


def get_trace_callbacks(settings: Settings | None = None) -> list[Any]:
    """Callbacks to pass in a LangGraph run config. Empty when tracing is disabled."""
    s = settings or get_settings()
    if not langsmith_enabled(s):
        return []
    try:
        from langchain_core.tracers.langchain import LangChainTracer
        from langsmith import Client

        client = Client(
            api_key=s.langsmith_api_key.get_secret_value(),
            hide_inputs=redact_payload,
            hide_outputs=redact_payload,
        )
        return [LangChainTracer(client=client, project_name=s.langsmith_project)]
    except Exception as exc:  # noqa: BLE001 - tracing must never break a workflow
        logger.error("langsmith_setup_failed", error=type(exc).__name__)
        return []


def run_config(thread_id: str, ticket_id: str, execution_id: str,
               settings: Settings | None = None) -> dict[str, Any]:
    """LangGraph run config: checkpoint thread plus searchable, PII-free trace metadata."""
    return {
        "configurable": {"thread_id": thread_id},
        "run_name": f"grievance:{ticket_id}",
        "tags": ["care-ai", "grievance-workflow"],
        "metadata": {"ticket_id": ticket_id, "execution_id": execution_id},
        "callbacks": get_trace_callbacks(settings),
    }


def setup_opentelemetry(app: Any, settings: Settings | None = None) -> bool:
    """Instrument FastAPI with OpenTelemetry when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set."""
    s = settings or get_settings()
    if not s.otel_endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": "care-ai"}))
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=s.otel_endpoint))
        )
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
        logger.info("opentelemetry_enabled")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("opentelemetry_setup_failed", error=type(exc).__name__)
        return False
