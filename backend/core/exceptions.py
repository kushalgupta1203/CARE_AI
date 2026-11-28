"""Domain exceptions shared across the backend."""

from __future__ import annotations


class CareAIError(Exception):
    """Base class for all CARE AI errors."""


class DatabaseError(CareAIError):
    """Raised when MongoDB is unreachable or a database operation fails."""


class ConfigurationError(CareAIError):
    """Raised when required configuration is missing or invalid."""


class AuthenticationError(CareAIError):
    """Credentials or token are missing, invalid or expired (HTTP 401)."""


class AuthorizationError(CareAIError):
    """Authenticated user lacks permission for the action (HTTP 403)."""


class NotFoundError(CareAIError):
    """Requested resource does not exist (HTTP 404)."""


class ConflictError(CareAIError):
    """Request conflicts with current state, e.g. duplicate email (HTTP 409)."""


class ValidationFailure(CareAIError):
    """Business-rule validation failed (HTTP 422)."""
