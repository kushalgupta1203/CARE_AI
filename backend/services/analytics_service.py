"""Aggregated business and AI-performance analytics (MongoDB aggregation)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.database import Database

from backend.core.exceptions import ValidationFailure
from backend.models.grievance import TERMINAL_STATUSES

_FINAL = [s.value for s in TERMINAL_STATUSES]
_HOUR_MS = 3_600_000


def _counts(db: Database, collection: str, field: str, match: dict[str, Any] | None = None) -> dict[str, int]:
    pipeline: list[dict[str, Any]] = []
    if match:
        pipeline.append({"$match": match})
    pipeline += [{"$group": {"_id": f"${field}", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}]
    return {str(r["_id"]): r["n"] for r in db[collection].aggregate(pipeline)}


def _avg(db: Database, collection: str, match: dict[str, Any], expr: dict[str, Any]) -> float | None:
    rows = list(db[collection].aggregate(
        [{"$match": match}, {"$group": {"_id": None, "avg": {"$avg": expr}}}]))
    return round(rows[0]["avg"], 2) if rows and rows[0]["avg"] is not None else None


def summary(db: Database, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    total = db.grievances.count_documents({})
    open_match = {"status": {"$nin": _FINAL}}
    resolved = {"resolved_at": {"$type": "date"}}

    resolution_hours = _avg(
        db, "grievances", resolved,
        {"$divide": [{"$subtract": ["$resolved_at", "$created_at"]}, _HOUR_MS]})
    resolved_count = db.grievances.count_documents(resolved)
    breached_after = db.grievances.count_documents(
        {**resolved, "$expr": {"$gt": ["$resolved_at", "$sla_due_at"]}})
    overdue_open = db.grievances.count_documents({**open_match, "sla_due_at": {"$lt": now}})

    approvals = _counts(db, "agent_approvals", "decision")
    decided = approvals.get("approved", 0) + approvals.get("rejected", 0)
    ratings = list(db.feedback.aggregate(
        [{"$group": {"_id": None, "avg": {"$avg": "$rating"}, "n": {"$sum": 1}}}]))
    executions = db.agent_executions.count_documents({})

    return {
        "generated_at": now,
        "grievances": {
            "total": total,
            "open": db.grievances.count_documents(open_match),
            "by_status": _counts(db, "grievances", "status"),
            "by_priority": _counts(db, "grievances", "priority"),
            "by_category": _counts(db, "grievances", "category"),
            "escalated": db.grievances.count_documents({"status": "escalated"}),
        },
        "resolution": {
            "resolved": resolved_count,
            "avg_resolution_hours": resolution_hours,
            "sla_breached_resolved": breached_after,
            "sla_met_rate": round(1 - breached_after / resolved_count, 3) if resolved_count else None,
            "sla_overdue_open": overdue_open,
        },
        "feedback": {
            "count": ratings[0]["n"] if ratings else 0,
            "avg_rating": round(ratings[0]["avg"], 2) if ratings else None,
        },
        "ai": {
            "executions": executions,
            "by_outcome": _counts(db, "agent_executions", "outcome"),
            "by_status": _counts(db, "agent_executions", "status"),
            "avg_llm_calls": _avg(db, "agent_executions", {}, "$llm_calls"),
            "avg_tokens": _avg(db, "agent_executions", {}, "$tokens_used"),
            "degraded_runs": db.agent_executions.count_documents(
                {"degraded.0": {"$exists": True}}),
            "injection_flagged": db.agent_executions.count_documents({"input_flagged": True}),
            "approvals": approvals,
            "approval_rate": round(approvals.get("approved", 0) / decided, 3) if decided else None,
            "avg_decision_hours": _avg(
                db, "agent_approvals", {"decided_at": {"$type": "date"}},
                {"$divide": [{"$subtract": ["$decided_at", "$created_at"]}, _HOUR_MS]}),
        },
    }


def agent_performance(db: Database) -> list[dict[str, Any]]:
    """Per-node statistics across all executions (latency, errors, LLM usage)."""
    rows = db.agent_executions.aggregate([
        {"$unwind": "$steps"},
        {"$group": {
            "_id": "$steps.node",
            "runs": {"$sum": 1},
            "avg_ms": {"$avg": "$steps.duration_ms"},
            "max_ms": {"$max": "$steps.duration_ms"},
            "errors": {"$sum": {"$cond": [{"$ifNull": ["$steps.error", False]}, 1, 0]}},
            "llm_calls": {"$sum": "$steps.llm_calls"},
            "tokens": {"$sum": "$steps.tokens"},
        }},
        {"$sort": {"runs": -1}},
    ])
    return [
        {"node": r["_id"], "runs": r["runs"], "avg_ms": round(r["avg_ms"], 1),
         "max_ms": round(r["max_ms"], 1), "errors": r["errors"],
         "error_rate": round(r["errors"] / r["runs"], 3), "llm_calls": r["llm_calls"],
         "tokens": r["tokens"]}
        for r in rows
    ]


def audit_logs(
    db: Database, *, resource_id: str | None = None, actor_id: str | None = None,
    action: str | None = None, outcome: str | None = None, skip: int = 0, limit: int = 50,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {}
    if resource_id:
        query["resource_id"] = resource_id
    if action:
        query["action"] = action
    if outcome:
        query["outcome"] = outcome
    if actor_id:
        try:
            query["actor_id"] = ObjectId(actor_id)
        except InvalidId as exc:
            raise ValidationFailure("Invalid actor_id") from exc
    rows = db.audit_logs.find(query).sort("created_at", -1).skip(max(skip, 0)).limit(
        max(1, min(limit, 200)))
    return [
        {**{k: v for k, v in r.items() if k not in {"_id", "actor_id"}},
         "id": str(r["_id"]), "actor_id": str(r["actor_id"]) if r.get("actor_id") else None}
        for r in rows
    ]
