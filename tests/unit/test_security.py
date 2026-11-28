"""Unit tests for password hashing and token helpers (no external services)."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from backend.core.config import Settings
from backend.core.exceptions import ConfigurationError
from backend.core.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)

SECRET = "x" * 48


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, JWT_SECRET=SECRET, ACCESS_TOKEN_EXPIRE_MINUTES=5)


def test_password_hash_is_argon2_and_verifies() -> None:
    hashed = hash_password("Correct1horse")
    assert hashed.startswith("$argon2")
    assert verify_password("Correct1horse", hashed)
    assert not verify_password("wrong-password1", hashed)


def test_verify_with_missing_hash_returns_false() -> None:
    assert verify_password("anything1", None) is False


def test_access_token_round_trip(settings: Settings) -> None:
    token, expires_in = create_access_token("u1", "admin", settings)
    payload = decode_access_token(token, settings)
    assert payload["sub"] == "u1" and payload["role"] == "admin"
    assert expires_in == 300


def test_expired_token_rejected(settings: Settings) -> None:
    past = datetime.now(UTC) - timedelta(hours=1)
    token, _ = create_access_token("u1", "customer", settings, now=past)
    with pytest.raises(TokenError):
        decode_access_token(token, settings)


def test_tampered_and_foreign_tokens_rejected(settings: Settings) -> None:
    token, _ = create_access_token("u1", "customer", settings)
    with pytest.raises(TokenError):
        decode_access_token(token[:-2] + "xx", settings)
    forged = jwt.encode({"sub": "u1", "exp": 9999999999}, "y" * 48, algorithm="HS256")
    with pytest.raises(TokenError):
        decode_access_token(forged, settings)


def test_alg_none_rejected(settings: Settings) -> None:
    unsigned = jwt.encode({"sub": "u1", "iss": "care-ai"}, None, algorithm="none")
    with pytest.raises(TokenError):
        decode_access_token(unsigned, settings)


def test_short_secret_refused() -> None:
    weak = Settings(_env_file=None, JWT_SECRET="short")
    with pytest.raises(ConfigurationError):
        create_access_token("u1", "customer", weak)


def test_refresh_token_hashing() -> None:
    a, b = generate_refresh_token(), generate_refresh_token()
    assert a != b and len(a) >= 40
    assert hash_refresh_token(a) == hash_refresh_token(a) != a
    assert len(hash_refresh_token(a)) == 64
