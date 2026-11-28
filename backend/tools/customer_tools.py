"""Read-only customer tools. They expose only fields an agent needs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from pymongo.database import Database

from backend.core.exceptions import NotFoundError


def get_customer_profile(db: Database, customer_id: str) -> dict[str, Any]:
    user = db.users.find_one(
        {"_id": ObjectId(customer_id)}, {"full_name": 1, "email": 1, "created_at": 1, "is_active": 1}
    )
    if not user:
        raise NotFoundError("Customer not found")
    created = user["created_at"]
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return {
        "customer_id": customer_id,
        "email": user["email"],
        "is_active": user["is_active"],
        "account_age_days": (datetime.now(UTC) - created).days,
    }


def get_customer_history(
    db: Database, customer_id: str, exclude_ticket: str | None = None, limit: int = 10
) -> list[dict[str, Any]]:
    """Recent grievances of the customer as compact summaries (no free text)."""
    query: dict[str, Any] = {"customer_id": ObjectId(customer_id)}
    if exclude_ticket:
        query["ticket_id"] = {"$ne": exclude_ticket}
    rows = db.grievances.find(query).sort("created_at", -1).limit(limit)
    return [
        {
            "ticket_id": g["ticket_id"],
            "category": g["category"],
            "status": g["status"],
            "created_at": g["created_at"].isoformat(),
            "resolution_action": (g.get("actual_resolution") or {}).get("action"),
        }
        for g in rows
    ]
