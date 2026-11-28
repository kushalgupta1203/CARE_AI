"""Append-only audit log writer."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from pymongo.database import Database
from pymongo.errors import PyMongoError

from backend.observability import metrics
from backend.observability.logging import get_logger

logger = get_logger(__name__)


def log_event(
    db: Database,
    action: str,
    outcome: str,
    *,
    actor_id: ObjectId | None = None,
    actor_role: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    ip_address: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Record an audit entry. A failure to write is logged but never raised, so an
    audit outage cannot turn a security failure response into a 500.

    ``details`` must not contain passwords or tokens."""
    entry = {
        "actor_id": actor_id,
        "actor_role": actor_role,
        "action": action,
        "outcome": outcome,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "ip_address": ip_address,
        "details": details or {},
        "created_at": datetime.now(UTC),
    }
    if action.startswith("auth."):
        metrics.AUTH_EVENTS.labels(f"{action}:{outcome}").inc()
    try:
        db.audit_logs.insert_one(entry)
    except PyMongoError as exc:
        logger.error("audit_write_failed", action=action, error=type(exc).__name__)
    logger.info(
        "audit",
        action=action,
        outcome=outcome,
        actor_id=str(actor_id) if actor_id else None,
        resource_id=resource_id,
    )
