"""FastAPI dependencies: database handle, current user, role guards."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.database import Database

from backend.core.exceptions import AuthenticationError, AuthorizationError
from backend.core.security import TokenError, decode_access_token
from backend.database import mongodb
from backend.models.user import Role
from backend.services.audit_service import log_event

_bearer = HTTPBearer(auto_error=False)


def get_db() -> Database:
    return mongodb.get_database()


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


DbDep = Annotated[Database, Depends(get_db)]


def get_current_user(
    request: Request,
    db: DbDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict[str, Any]:
    """Resolve the bearer token to an active user. The role is read from the
    database, not the token, so role changes and deactivation apply immediately."""
    if credentials is None:
        raise AuthenticationError("Not authenticated")
    try:
        payload = decode_access_token(credentials.credentials)
        user = db.users.find_one({"_id": ObjectId(payload["sub"])})
    except (TokenError, InvalidId) as exc:
        log_event(
            db,
            "auth.token_validation",
            "failure",
            ip_address=client_ip(request),
            details={"reason": str(exc)},
        )
        raise AuthenticationError("Invalid or expired token") from exc
    if user is None or not user["is_active"]:
        raise AuthenticationError("Invalid or expired token")
    return user


CurrentUser = Annotated[dict[str, Any], Depends(get_current_user)]


def require_role(*roles: Role) -> Callable[..., dict[str, Any]]:
    """Dependency factory: allow only the listed roles."""
    allowed = {r.value for r in roles}

    def _guard(request: Request, db: DbDep, user: CurrentUser) -> dict[str, Any]:
        if user["role"] not in allowed:
            log_event(
                db,
                "authz.denied",
                "denied",
                actor_id=user["_id"],
                actor_role=user["role"],
                resource_type="endpoint",
                resource_id=request.url.path,
                ip_address=client_ip(request),
            )
            raise AuthorizationError("You do not have permission to perform this action")
        return user

    return _guard
