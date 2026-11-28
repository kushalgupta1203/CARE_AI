"""Runs, resumes and records AI workflow executions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from langgraph.types import Command
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from backend.agents.budget import ExecutionBudget
from backend.agents.llm_factory import StructuredLLM, get_llm_client
from backend.core.config import Settings, get_settings
from backend.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationFailure,
)
from backend.models.grievance import TERMINAL_STATUSES, Status
from backend.models.user import Role
from backend.observability import metrics
from backend.observability.logging import get_logger
from backend.observability.tracing import run_config
from backend.services import grievance_service as gs
from backend.services.audit_service import log_event
from backend.workflows.checkpoints import get_checkpointer
from backend.workflows.grievance_graph import build_graph, initial_state
from backend.workflows.nodes import GraphDeps

logger = get_logger(__name__)

STAFF = {Role.SUPPORT_AGENT.value, Role.ADMIN.value}


def _now() -> datetime:
    return datetime.now(UTC)


def _oid(value: str, what: str = "Execution") -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError) as exc:
        raise NotFoundError(f"{what} not found") from exc


def _graph(db: Database, llm: StructuredLLM | None, settings: Settings):
    deps = GraphDeps(db=db, llm=llm or get_llm_client(), settings=settings)
    return build_graph(deps, get_checkpointer(db))


# ---- Start ------------------------------------------------------------------------------------
def start_workflow(
    db: Database,
    grievance: dict[str, Any],
    triggered_by: dict[str, Any] | None,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Create an execution record. Returns ``(execution, created)``.

    Idempotent: the same ``idempotency_key``, or any run already active for the
    grievance, returns the existing execution instead of starting a duplicate.
    """
    if Status(grievance["status"]) in TERMINAL_STATUSES:
        raise ValidationFailure("This grievance is already in a final state")
    if idempotency_key:
        existing = db.agent_executions.find_one({"idempotency_key": idempotency_key})
        if existing:
            return existing, False
    active = db.agent_executions.find_one({"grievance_id": grievance["_id"], "active": True})
    if active:
        return active, False

    doc = {
        "grievance_id": grievance["_id"],
        "thread_id": f"{grievance['ticket_id']}-{uuid.uuid4().hex[:8]}",
        "idempotency_key": idempotency_key,
        "status": "running",
        "active": True,
        "current_node": "intake",
        "steps": [],
        "classification": None,
        "confidence": None,
        "llm_calls": 0,
        "tokens_used": 0,
        "error": None,
        "triggered_by": triggered_by["_id"] if triggered_by else None,
        "started_at": _now(),
        "completed_at": None,
    }
    try:
        doc["_id"] = db.agent_executions.insert_one(doc).inserted_id
    except DuplicateKeyError:
        racer = db.agent_executions.find_one(
            {"$or": [{"idempotency_key": idempotency_key} if idempotency_key else {"_id": None},
                     {"grievance_id": grievance["_id"], "active": True}]}
        )
        if racer:
            return racer, False
        raise
    log_event(db, "agent.workflow_start", "success",
              actor_id=triggered_by["_id"] if triggered_by else None,
              actor_role=triggered_by["role"] if triggered_by else "system",
              resource_type="grievance", resource_id=grievance["ticket_id"],
              details={"execution_id": str(doc["_id"])})
    return doc, True


# ---- Run / resume --------------------------------------------------------------------------------
def run_workflow(
    db: Database, execution_id: ObjectId, llm: StructuredLLM | None = None,
    settings: Settings | None = None,
) -> None:
    """Execute the graph until it finishes or pauses for human approval."""
    settings = settings or get_settings()
    ex = db.agent_executions.find_one({"_id": execution_id})
    g = db.grievances.find_one({"_id": ex["grievance_id"]}) if ex else None
    if not ex or not g:
        return
    try:
        if g["status"] in {Status.SUBMITTED.value, Status.REOPENED.value}:
            g = gs.system_transition(db, g, Status.UNDER_REVIEW, "AI workflow started")
        customer = db.users.find_one({"_id": g["customer_id"]}) or {}
        state = initial_state(g, customer.get("email", ""), str(ex["_id"]),
                              ExecutionBudget.new(settings))
        graph = _graph(db, llm, settings)
        config = run_config(ex["thread_id"], g["ticket_id"], str(ex["_id"]), settings)
        graph.invoke(state, config)
        _finalize(db, ex, graph, config)
    except Exception as exc:  # noqa: BLE001 - never leave an execution stuck as "running"
        _fail(db, ex, g, exc)


def resume_workflow(
    db: Database, execution_id: ObjectId, decision: dict[str, Any],
    llm: StructuredLLM | None = None, settings: Settings | None = None,
) -> None:
    """Continue a paused workflow with an authenticated human decision."""
    settings = settings or get_settings()
    ex = db.agent_executions.find_one({"_id": execution_id})
    if not ex:
        return
    g = db.grievances.find_one({"_id": ex["grievance_id"]})
    try:
        graph = _graph(db, llm, settings)
        config = run_config(ex["thread_id"], (g or {}).get("ticket_id", ""), str(ex["_id"]), settings)
        graph.invoke(Command(resume=decision), config)
        _finalize(db, ex, graph, config)
    except Exception as exc:  # noqa: BLE001
        _fail(db, ex, g, exc)


def _finalize(db: Database, ex: dict[str, Any], graph: Any, config: dict[str, Any]) -> None:
    snap = graph.get_state(config)
    values = snap.values or {}
    _record_step_metrics(values.get("trace", [])[len(ex.get("steps") or []):])
    budget = values.get("budget", {})
    confidences = values.get("confidence", {})
    sets: dict[str, Any] = {
        "steps": values.get("trace", []),
        "classification": values.get("classification"),
        "confidence": min(confidences.values()) if confidences else None,
        "confidences": confidences,
        "llm_calls": budget.get("llm_calls", 0),
        "tokens_used": budget.get("tokens", 0),
        "error": values.get("error"),
        "degraded": values.get("degraded", []),
        "outcome": values.get("outcome"),
        "input_flagged": values.get("input_flagged", False),
        # Snapshot of the decision-relevant parts of the final state, for review and UI.
        "proposal": values.get("proposal"),
        "compliance": values.get("compliance"),
        "escalation": values.get("escalation"),
        "reflection": values.get("reflection"),
        "retrieval": _retrieval_summary(values.get("retrieval")),
    }
    update: dict[str, Any] = {"$set": sets}
    if snap.next:  # paused at the human-approval interrupt
        sets.update(status="awaiting_approval", current_node=snap.next[0])
        log_event(db, "agent.awaiting_approval", "success", resource_type="execution",
                  resource_id=str(ex["_id"]))
    else:
        sets.update(
            status="completed" if values.get("outcome") else "failed",
            current_node="end", completed_at=_now(),
        )
        update["$unset"] = {"active": ""}
        gs.set_workflow_active(db, ex["grievance_id"], False)
        metrics.WORKFLOW_RUNS.labels(values.get("outcome") or "failed").inc()
        metrics.WORKFLOW_DURATION.observe(budget.get("elapsed_seconds", 0.0))
        log_event(db, "agent.workflow_end", "success", resource_type="execution",
                  resource_id=str(ex["_id"]), details={"outcome": values.get("outcome")})
    db.agent_executions.update_one({"_id": ex["_id"]}, update)


def _retrieval_summary(retrieval: dict[str, Any] | None) -> dict[str, Any] | None:
    if not retrieval:
        return None
    return {
        "sufficient": retrieval["sufficient"],
        "confidence": retrieval["confidence"],
        "reason": retrieval.get("reason"),
        "sources": sorted({c["title"] for c in retrieval["citations"]}),
    }


def _record_step_metrics(new_steps: list[dict[str, Any]]) -> None:
    """Export per-node timings, LLM usage and tool outcomes for steps not yet counted."""
    for step in new_steps:
        node = step["node"]
        metrics.NODE_DURATION.labels(node).observe(step["duration_ms"] / 1000)
        if step.get("llm_calls"):
            metrics.LLM_CALLS.labels(node).inc(step["llm_calls"])
            metrics.LLM_TOKENS.labels(node).inc(step.get("tokens", 0))
        for tool in step.get("tools", []):
            metrics.TOOL_CALLS.labels(tool["tool"], "ok" if tool["ok"] else "error").inc()


def _fail(db: Database, ex: dict[str, Any], g: dict[str, Any] | None, exc: Exception) -> None:
    logger.error("workflow_failed", execution_id=str(ex["_id"]), error=type(exc).__name__)
    db.agent_executions.update_one(
        {"_id": ex["_id"]},
        {"$set": {"status": "failed", "error": f"{type(exc).__name__}", "completed_at": _now(),
                  "current_node": "failed"}, "$unset": {"active": ""}},
    )
    if g:
        gs.set_workflow_active(db, g["_id"], False)
    log_event(db, "agent.workflow_end", "failure", resource_type="execution",
              resource_id=str(ex["_id"]), details={"error": type(exc).__name__})


# ---- Human decision -------------------------------------------------------------------------------------
def record_decision(
    db: Database, approver: dict[str, Any], grievance: dict[str, Any], approve: bool,
    comment: str | None, refund_amount: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate and durably record an approval decision. Returns ``(execution, payload)``;
    the caller then runs ``resume_workflow(execution["_id"], payload)``.

    Only authenticated support agents / admins reach this. The LLM never decides.
    """
    if approver["role"] not in STAFF:
        raise AuthorizationError("Only support agents and admins can decide")
    ex = db.agent_executions.find_one(
        {"grievance_id": grievance["_id"], "status": "awaiting_approval"}
    )
    if not ex:
        raise ValidationFailure("No AI workflow is awaiting approval for this grievance")
    pending = db.agent_approvals.find_one({"execution_id": ex["_id"], "decision": "pending"})
    if not pending:
        raise ValidationFailure("No pending approval found")
    if approve and pending.get("requires_admin") and approver["role"] != Role.ADMIN.value:
        raise AuthorizationError("This resolution exceeds the refund limit and needs an admin")

    proposed = pending.get("proposed_action") or {}
    amount = proposed.get("refund_amount") or None
    if approve and proposed.get("action") == "refund":
        if amount is None:
            if not refund_amount:
                raise ValidationFailure("Enter the refund amount to approve this refund")
            amount = float(refund_amount)
        limit = get_settings().refund_auto_limit
        if amount > limit and approver["role"] != Role.ADMIN.value:
            raise AuthorizationError(f"Refunds above {limit:g} require admin approval")
    elif refund_amount:
        raise ValidationFailure("refund_amount only applies when approving a refund")
    now = _now()
    decision = "approved" if approve else "rejected"
    claimed = db.agent_approvals.find_one_and_update(
        {"_id": pending["_id"], "decision": "pending"},
        {"$set": {"decision": decision, "decided_by": approver["_id"], "decided_at": now,
                  "comment": comment,
                  "modified_action": {"refund_amount": amount} if refund_amount else None}},
    )
    if claimed is None:
        raise ConflictError("This approval was already decided")
    running = db.agent_executions.find_one_and_update(
        {"_id": ex["_id"], "status": "awaiting_approval"},
        {"$set": {"status": "running", "current_node": decision}},
        return_document=ReturnDocument.AFTER,
    )
    if running is None:  # pragma: no cover - lost a race after claiming
        raise ConflictError("Workflow state changed, please reload")
    metrics.APPROVALS.labels(decision).inc()
    log_event(db, f"agent.approval_{decision}", "success", actor_id=approver["_id"],
              actor_role=approver["role"], resource_type="grievance",
              resource_id=grievance["ticket_id"], details={"execution_id": str(ex["_id"])})
    payload = {"decision": decision, "decided_by": str(approver["_id"]),
               "approver_role": approver["role"], "comment": comment, "decided_at": now.isoformat(),
               "refund_amount": amount if approve and proposed.get("action") == "refund" else None}
    return running, payload


# ---- Queries ------------------------------------------------------------------------------------------------
def list_executions(db: Database, grievance: dict[str, Any]) -> list[dict[str, Any]]:
    return list(db.agent_executions.find({"grievance_id": grievance["_id"]}).sort("started_at", -1))


def get_execution(db: Database, execution_id: str) -> dict[str, Any]:
    ex = db.agent_executions.find_one({"_id": _oid(execution_id)})
    if not ex:
        raise NotFoundError("Execution not found")
    return ex


def pending_approvals(db: Database) -> list[dict[str, Any]]:
    rows = list(db.agent_approvals.find({"decision": "pending"}).sort("created_at", 1))
    tickets = {g["_id"]: g["ticket_id"] for g in db.grievances.find(
        {"_id": {"$in": [r["grievance_id"] for r in rows]}}, {"ticket_id": 1})}
    return [{**r, "ticket_id": tickets.get(r["grievance_id"], "")} for r in rows]
