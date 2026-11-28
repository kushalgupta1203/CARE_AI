"""Password hashing, JWT access tokens and opaque refresh tokens."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pwdlib import PasswordHash

from backend.core.config import Settings, get_settings
from backend.core.exceptions import ConfigurationError

MIN_SECRET_LENGTH = 32
_ISSUER = "care-ai"

_password_hasher = PasswordHash.recommended()  # Argon2id
# Verified against when the account does not exist, so login timing does not
# reveal which emails are registered.
_DUMMY_HASH = _password_hasher.hash("not-a-real-password-0")


class TokenError(Exception):
    """Raised for invalid, expired or malformed tokens."""


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-ish time check; hashes against a dummy when ``password_hash`` is None."""
    if password_hash is None:
        _password_hasher.verify(password, _DUMMY_HASH)
        return False
    return _password_hasher.verify(password, password_hash)


def _secret(settings: Settings) -> str:
    secret = settings.jwt_secret.get_secret_value()
    if len(secret) < MIN_SECRET_LENGTH:
        raise ConfigurationError(f"JWT_SECRET must be set and at least {MIN_SECRET_LENGTH} characters")
    return secret


def create_access_token(
    user_id: str, role: str, settings: Settings | None = None, now: datetime | None = None
) -> tuple[str, int]:
    """Return ``(token, expires_in_seconds)``."""
    settings = settings or get_settings()
    issued = now or datetime.now(UTC)
    lifetime = timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": user_id,
        "role": role,
        "type": "access",
        "iss": _ISSUER,
        "jti": uuid.uuid4().hex,
        "iat": issued,
        "exp": issued + lifetime,
    }
    token = jwt.encode(payload, _secret(settings), algorithm=settings.jwt_algorithm)
    return token, int(lifetime.total_seconds())


def decode_access_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    """Validate signature, expiry, issuer and token type. Raises ``TokenError``."""
    settings = settings or get_settings()
    try:
        payload = jwt.decode(
            token,
            _secret(settings),
            algorithms=[settings.jwt_algorithm],
            issuer=_ISSUER,
            options={"require": ["exp", "iat", "sub", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError(type(exc).__name__) from exc
    if payload.get("type") != "access":
        raise TokenError("WrongTokenType")
    return payload


def generate_refresh_token() -> str:
    """Opaque, high-entropy refresh token. Only its hash is stored."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
