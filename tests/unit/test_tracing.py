"""Unit tests for trace redaction and tracing configuration."""

from backend.core.config import Settings
from backend.observability.tracing import (
    get_trace_callbacks,
    langsmith_enabled,
    redact_payload,
    redact_text,
    run_config,
    setup_opentelemetry,
)


def test_redacts_pii_in_text():
    out = redact_text("Mail me at jo.doe@example.com or call +1 (555) 123-4567, card 4111111111111111")
    assert "jo.doe@example.com" not in out and "555" not in out and "4111111111111111" not in out
    assert "[email]" in out and "[phone]" in out and "[number]" in out


def test_redacts_nested_payload_and_secret_keys():
    data = {"messages": [{"content": "reach a@b.co"}], "api_key": "sk-123", "n": 5}
    out = redact_payload(data)
    assert out["messages"][0]["content"] == "reach [email]"
    assert out["api_key"] == "[redacted]" and out["n"] == 5


def test_tracing_disabled_by_default_returns_no_callbacks():
    s = Settings(_env_file=None)
    assert not langsmith_enabled(s) and get_trace_callbacks(s) == []


def test_tracing_needs_both_flag_and_key():
    assert not langsmith_enabled(Settings(_env_file=None, LANGSMITH_TRACING="true"))
    assert not langsmith_enabled(Settings(_env_file=None, LANGSMITH_API_KEY="k"))


def test_enabled_tracing_builds_one_tracer():
    s = Settings(_env_file=None, LANGSMITH_TRACING="true", LANGSMITH_API_KEY="lsv2_dummy",
                 LANGSMITH_PROJECT="care-test")
    callbacks = get_trace_callbacks(s)
    assert len(callbacks) == 1 and type(callbacks[0]).__name__ == "LangChainTracer"


def test_run_config_has_metadata_without_pii():
    cfg = run_config("thread-1", "CARE-20261126-ABC123", "exec-1", Settings(_env_file=None))
    assert cfg["configurable"]["thread_id"] == "thread-1"
    assert cfg["metadata"] == {"ticket_id": "CARE-20261126-ABC123", "execution_id": "exec-1"}
    assert cfg["callbacks"] == []


def test_opentelemetry_off_without_endpoint():
    assert setup_opentelemetry(object(), Settings(_env_file=None)) is False
