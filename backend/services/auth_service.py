"""Authentication and user-management business logic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from backend.core.config import Settings, get_settings
from backend.core.exceptions import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    ValidationFailure,
)
from backend.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from backend.models.user import (
    CreateStaffRequest,
    ProfileUpdate,
    RegisterRequest,
    Role,
    TokenPair,
)
from backend.observability.logging import get_logger
from backend.services.audit_service import log_event

logger = get_logger(__name__)

_INVALID_CREDENTIALS = "Invalid email or password"


def _now() -> datetime:
    return datetime.now(UTC)


def _oid(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError) as exc:
        raise NotFoundError("User not found") from exc


def _insert_user(
    db: Database, email: str, password: str, full_name: str, role: Role, phone: str | None
) -> dict[str, Any]:
    now = _now()
    doc = {
        "email": email.lower(),
        "password_hash": hash_password(password),
        "full_name": full_name.strip(),
        "phone": phone,
        "role": role.value,
        "is_active": True,
        "last_login_at": None,
        "created_at": now,
        "updated_at": now,
    }
    try:
        doc["_id"] = db.users.insert_one(doc).inserted_id
    except DuplicateKeyError as exc:
        raise ConflictError("Email is already registered") from exc
    return doc


# ---- Registration -------------------------------------------------------------
def register_customer(db: Database, req: RegisterRequest, ip: str | None = None) -> dict[str, Any]:
    """Self-registration. The role is always ``customer``."""
    user = _insert_user(db, req.email, req.password, req.full_name, Role.CUSTOMER, req.phone)
    log_event(
        db,
        "user.register",
        "success",
        actor_id=user["_id"],
        actor_role=Role.CUSTOMER.value,
        resource_type="user",
        resource_id=str(user["_id"]),
        ip_address=ip,
    )
    return user


def create_user_as_admin(
    db: Database, admin: dict[str, Any], req: CreateStaffRequest, ip: str | None = None
) -> dict[str, Any]:
    user = _insert_user(db, req.email, req.password, req.full_name, req.role, None)
    log_event(
        db,
        "user.create_by_admin",
        "success",
        actor_id=admin["_id"],
        actor_role=admin["role"],
        resource_type="user",
        resource_id=str(user["_id"]),
        ip_address=ip,
        details={"role": req.role.value},
    )
    return user


# ---- Tokens -------------------------------------------------------------------
def _issue_tokens(db: Database, user: dict[str, Any], settings: Settings) -> TokenPair:
    access, expires_in = create_access_token(str(user["_id"]), user["role"], settings)
    refresh = generate_refresh_token()
    now = _now()
    db.refresh_tokens.insert_one(
        {
            "user_id": user["_id"],
            "token_hash": hash_refresh_token(refresh),
            "expires_at": now + timedelta(days=settings.refresh_token_expire_days),
            "revoked": False,
            "revoked_at": None,
            "created_at": now,
        }
    )
    return TokenPair(access_token=access, refresh_token=refresh, expires_in=expires_in)


def revoke_all_tokens(db: Database, user_id: ObjectId) -> int:
    result = db.refresh_tokens.update_many(
        {"user_id": user_id, "revoked": False}, {"$set": {"revoked": True, "revoked_at": _now()}}
    )
    return result.modified_count


# ---- Login / refresh / logout -----------------------------------------------------
def login(
    db: Database,
    email: str,
    password: str,
    ip: str | None = None,
    settings: Settings | None = None,
) -> TokenPair:
    settings = settings or get_settings()
    user = db.users.find_one({"email": email.lower()})
    password_ok = verify_password(password, user["password_hash"] if user else None)

    if not user or not password_ok or not user["is_active"]:
        reason = "unknown_user" if not user else "bad_password" if not password_ok else "inactive"
        log_event(
            db,
            "auth.login",
            "failure",
            actor_id=user["_id"] if user else None,
            resource_type="user",
            ip_address=ip,
            details={"reason": reason},
        )
        raise AuthenticationError(_INVALID_CREDENTIALS)

    db.users.update_one({"_id": user["_id"]}, {"$set": {"last_login_at": _now()}})
    tokens = _issue_tokens(db, user, settings)
    log_event(
        db,
        "auth.login",
        "success",
        actor_id=user["_id"],
        actor_role=user["role"],
        resource_type="user",
        resource_id=str(user["_id"]),
        ip_address=ip,
    )
    return tokens


def refresh(
    db: Database, refresh_token: str, ip: str | None = None, settings: Settings | None = None
) -> TokenPair:
    """Rotate a refresh token. Presenting an already-used token revokes the whole
    session family for that user (reuse detection)."""
    settings = settings or get_settings()
    token_hash = hash_refresh_token(refresh_token)
    now = _now()

    # Atomic claim: only one caller can flip revoked False -> True.
    claimed = db.refresh_tokens.find_one_and_update(
        {"token_hash": token_hash, "revoked": False, "expires_at": {"$gt": now}},
        {"$set": {"revoked": True, "revoked_at": now}},
        return_document=ReturnDocument.BEFORE,
    )
    if claimed is None:
        stale = db.refresh_tokens.find_one({"token_hash": token_hash})
        if stale is not None and stale["revoked"]:
            revoke_all_tokens(db, stale["user_id"])
            log_event(
                db,
                "auth.refresh_reuse_detected",
                "denied",
                actor_id=stale["user_id"],
                resource_type="user",
                resource_id=str(stale["user_id"]),
                ip_address=ip,
            )
        else:
            log_event(db, "auth.refresh", "failure", ip_address=ip, details={"reason": "invalid"})
        raise AuthenticationError("Invalid or expired refresh token")

    user = db.users.find_one({"_id": claimed["user_id"]})
    if not user or not user["is_active"]:
        log_event(
            db, "auth.refresh", "denied", actor_id=claimed["user_id"], details={"reason": "inactive"}
        )
        raise AuthenticationError("Invalid or expired refresh token")

    tokens = _issue_tokens(db, user, settings)
    log_event(
        db,
        "auth.refresh",
        "success",
        actor_id=user["_id"],
        actor_role=user["role"],
        resource_type="user",
        resource_id=str(user["_id"]),
        ip_address=ip,
    )
    return tokens


def logout(db: Database, refresh_token: str, ip: str | None = None) -> None:
    """Revoke a single refresh token. Idempotent: unknown tokens are ignored."""
    doc = db.refresh_tokens.find_one_and_update(
        {"token_hash": hash_refresh_token(refresh_token), "revoked": False},
        {"$set": {"revoked": True, "revoked_at": _now()}},
    )
    if doc:
        log_event(
            db,
            "auth.logout",
            "success",
            actor_id=doc["user_id"],
            resource_type="user",
            resource_id=str(doc["user_id"]),
            ip_address=ip,
        )


# ---- Profile / user management -----------------------------------------------------
def get_user(db: Database, user_id: str) -> dict[str, Any]:
    user = db.users.find_one({"_id": _oid(user_id)})
    if not user:
        raise NotFoundError("User not found")
    return user


def list_users(
    db: Database, role: Role | None = None, skip: int = 0, limit: int = 50
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"role": role.value} if role else {}
    limit = max(1, min(limit, 200))
    return list(db.users.find(query).sort("created_at", -1).skip(max(skip, 0)).limit(limit))


def update_profile(db: Database, user: dict[str, Any], changes: ProfileUpdate) -> dict[str, Any]:
    fields = changes.model_dump(exclude_unset=True)
    if not fields:
        return user
    fields["updated_at"] = _now()
    updated = db.users.find_one_and_update(
        {"_id": user["_id"]}, {"$set": fields}, return_document=ReturnDocument.AFTER
    )
    log_event(
        db,
        "user.profile_update",
        "success",
        actor_id=user["_id"],
        actor_role=user["role"],
        resource_type="user",
        resource_id=str(user["_id"]),
        details={"fields": sorted(k for k in fields if k != "updated_at")},
    )
    return updated


def change_password(
    db: Database, user: dict[str, Any], current_password: str, new_password: str
) -> None:
    if not verify_password(current_password, user["password_hash"]):
        log_event(
            db,
            "user.password_change",
            "failure",
            actor_id=user["_id"],
            actor_role=user["role"],
            resource_id=str(user["_id"]),
        )
        raise AuthenticationError("Current password is incorrect")
    db.users.update_one(
        {"_id": user["_id"]},
        {"$set": {"password_hash": hash_password(new_password), "updated_at": _now()}},
    )
    revoke_all_tokens(db, user["_id"])
    log_event(
        db,
        "user.password_change",
        "success",
        actor_id=user["_id"],
        actor_role=user["role"],
        resource_type="user",
        resource_id=str(user["_id"]),
    )


def set_role(
    db: Database, admin: dict[str, Any], user_id: str, role: Role, ip: str | None = None
) -> dict[str, Any]:
    target = get_user(db, user_id)
    if target["_id"] == admin["_id"]:
        raise ValidationFailure("Admins cannot change their own role")
    previous = target["role"]
    updated = db.users.find_one_and_update(
        {"_id": target["_id"]},
        {"$set": {"role": role.value, "updated_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    # Existing sessions carry the old role; force re-authentication.
    revoke_all_tokens(db, target["_id"])
    log_event(
        db,
        "user.role_change",
        "success",
        actor_id=admin["_id"],
        actor_role=admin["role"],
        resource_type="user",
        resource_id=str(target["_id"]),
        ip_address=ip,
        details={"from": previous, "to": role.value},
    )
    return updated


def set_active(
    db: Database, admin: dict[str, Any], user_id: str, is_active: bool, ip: str | None = None
) -> dict[str, Any]:
    target = get_user(db, user_id)
    if target["_id"] == admin["_id"]:
        raise ValidationFailure("Admins cannot deactivate their own account")
    updated = db.users.find_one_and_update(
        {"_id": target["_id"]},
        {"$set": {"is_active": is_active, "updated_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    if not is_active:
        revoke_all_tokens(db, target["_id"])
    log_event(
        db,
        "user.activate" if is_active else "user.deactivate",
        "success",
        actor_id=admin["_id"],
        actor_role=admin["role"],
        resource_type="user",
        resource_id=str(target["_id"]),
        ip_address=ip,
    )
    return updated

