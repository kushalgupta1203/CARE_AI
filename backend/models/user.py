"""Pydantic models for users and authentication payloads."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, EmailStr, Field, field_validator


class Role(StrEnum):
    CUSTOMER = "customer"
    SUPPORT_AGENT = "support_agent"
    ADMIN = "admin"


def _validate_password_strength(value: str) -> str:
    if len(value) < 8 or len(value) > 128:
        raise ValueError("Password must be 8 to 128 characters long")
    if not any(c.isalpha() for c in value) or not any(c.isdigit() for c in value):
        raise ValueError("Password must contain at least one letter and one digit")
    return value


class RegisterRequest(BaseModel):
    """Public self-registration. Always creates a customer."""

    email: EmailStr
    password: str
    full_name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=30)

    _check_password = field_validator("password")(_validate_password_strength)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=512)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds")


class UserPublic(BaseModel):
    """User representation safe to return from the API (no password hash)."""

    id: str
    email: EmailStr
    full_name: str
    phone: str | None = None
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=30)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str

    _check_password = field_validator("new_password")(_validate_password_strength)


class RoleUpdate(BaseModel):
    role: Role


class ActiveUpdate(BaseModel):
    is_active: bool


class CreateStaffRequest(BaseModel):
    """Admin-created account (any role)."""

    email: EmailStr
    password: str
    full_name: str = Field(min_length=1, max_length=120)
    role: Role

    _check_password = field_validator("password")(_validate_password_strength)


def user_to_public(doc: dict) -> UserPublic:
    """Convert a MongoDB user document into the public schema."""
    return UserPublic(
        id=str(doc["_id"]),
        email=doc["email"],
        full_name=doc["full_name"],
        phone=doc.get("phone"),
        role=Role(doc["role"]),
        is_active=doc["is_active"],
        created_at=doc["created_at"],
        last_login_at=doc.get("last_login_at"),
    )
