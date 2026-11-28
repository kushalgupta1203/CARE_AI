"""Unit tests for settings and log redaction (no external services)."""

import pytest
from pydantic import ValidationError

from backend.core.config import Settings
from backend.observability.logging import REDACTED, redact_sensitive


def _settings(**env: str) -> Settings:
    return Settings(_env_file=None, **env)


def test_accepts_mongo_uri_and_gemini_key_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONGO_URI", '"mongodb://localhost:27017"')
    monkeypatch.setenv("GEMINI_API_KEY", "abc123")
    s = Settings(_env_file=None)
    assert s.mongodb_uri.get_secret_value() == "mongodb://localhost:27017"
    assert s.google_api_key.get_secret_value() == "abc123"


def test_rejects_non_mongodb_scheme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONGO_URI", "https://localhost:27017")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_secrets_not_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-key")
    assert "super-secret-key" not in repr(Settings(_env_file=None))


def test_invalid_log_level_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_redaction_masks_nested_sensitive_keys() -> None:
    event = {
        "event": "login",
        "password": "hunter2",
        "payload": {"refresh_token": "abc", "email": "a@b.co"},
        "items": [{"api_key": "k"}],
    }
    out = redact_sensitive(None, "info", event)
    assert out["password"] == REDACTED
    assert out["payload"]["refresh_token"] == REDACTED
    assert out["payload"]["email"] == "a@b.co"
    assert out["items"][0]["api_key"] == REDACTED
