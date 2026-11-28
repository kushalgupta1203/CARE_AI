"""AI workflow endpoints (staff only). The frontend never calls agent tools directly."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, status
from pydantic import BaseModel, Field

from backend.core.dependencies import DbDep, require_role
from backend.models.grievance import ResolutionDecision
from backend.models.user import Role
from backend.services import agent_service as svc
from backend.services import grievance_service as gs

router = APIRouter(prefix="/agent", tags=["agent"])
Staff = Annotated[dict, Depends(require_role(Role.SUPPORT_AGENT, Role.ADMIN))]


class ExecutionOut(BaseModel):
    id: str
    ticket_id: str | None = None
    status: str
    current_node: str | None = None
    outcome: str | None = None
    created: bool = True
    classification: dict[str, Any] | None = None
    confidence: float | None = None
    confidences: dict[str, float] = Field(default_factory=dict)
    llm_calls: int = 0
    tokens_used: int = 0
    degraded: list[str] = Field(default_factory=list)
    error: str | None = None
    steps: list[dict[str, Any]] | None = None
    proposal: dict[str, Any] | None = None
    compliance: dict[str, Any] | None = None
    retrieval: dict[str, Any] | None = None
    escalation: dict[str, Any] | None = None
    reflection: dict[str, Any] | None = None
    started_at: Any = None
    completed_at: Any = None


def execution_out(ex: dict[str, Any], ticket_id: str | None = None, created: bool = True,
                  include_steps: bool = False) -> ExecutionOut:
    return ExecutionOut(
        id=str(ex["_id"]), ticket_id=ticket_id, status=ex["status"],
        current_node=ex.get("current_node"), outcome=ex.get("outcome"), created=created,
        classification=ex.get("classification"), confidence=ex.get("confidence"),
        confidences=ex.get("confidences") or {}, llm_calls=ex.get("llm_calls", 0),
        tokens_used=ex.get("tokens_used", 0), degraded=ex.get("degraded", []),
        error=ex.get("error"), steps=ex.get("steps") if include_steps else None,
        proposal=ex.get("proposal"), compliance=ex.get("compliance"),
        retrieval=ex.get("retrieval"), escalation=ex.get("escalation"),
        reflection=ex.get("reflection"),
        started_at=ex.get("started_at"), completed_at=ex.get("completed_at"),
    )


@router.post("/grievances/{ticket_id}/run", response_model=ExecutionOut,
             status_code=status.HTTP_202_ACCEPTED)
def run(
    ticket_id: str, staff: Staff, db: DbDep, background: BackgroundTasks,
    idempotency_key: Annotated[str | None, Header(max_length=120)] = None,
) -> ExecutionOut:
    """Start the AI workflow. Repeating the call (same Idempotency-Key, or while a run is
    active) returns the existing execution instead of starting another."""
    g = gs.get_by_ticket(db, staff, ticket_id)
    ex, created = svc.start_workflow(db, g, staff, idempotency_key)
    if created:
        background.add_task(svc.run_workflow, db, ex["_id"])
    return execution_out(ex, ticket_id, created)


@router.get("/grievances/{ticket_id}/executions", response_model=list[ExecutionOut])
def executions(ticket_id: str, staff: Staff, db: DbDep) -> list[ExecutionOut]:
    g = gs.get_by_ticket(db, staff, ticket_id)
    return [execution_out(e, ticket_id) for e in svc.list_executions(db, g)]


@router.get("/executions/{execution_id}", response_model=ExecutionOut)
def execution_detail(execution_id: str, staff: Staff, db: DbDep) -> ExecutionOut:
    ex = svc.get_execution(db, execution_id)
    g = db.grievances.find_one({"_id": ex["grievance_id"]}, {"ticket_id": 1})
    return execution_out(ex, g["ticket_id"] if g else None, include_steps=True)


@router.get("/approvals/pending")
def pending(staff: Staff, db: DbDep) -> list[dict[str, Any]]:
    return [
        {
            "approval_id": str(a["_id"]), "execution_id": str(a["execution_id"]),
            "ticket_id": a["ticket_id"], "proposed_action": a["proposed_action"],
            "requires_admin": a.get("requires_admin", False), "created_at": a["created_at"],
        }
        for a in svc.pending_approvals(db)
    ]


@router.post("/grievances/{ticket_id}/decision", response_model=ExecutionOut,
             status_code=status.HTTP_202_ACCEPTED)
def decide(
    ticket_id: str, body: ResolutionDecision, staff: Staff, db: DbDep, background: BackgroundTasks
) -> ExecutionOut:
    """Approve or reject the AI-proposed resolution. The decision is made by the
    authenticated caller (role-checked), then the paused workflow resumes."""
    g = gs.get_by_ticket(db, staff, ticket_id)
    ex, payload = svc.record_decision(db, staff, g, body.approve, body.comment, body.refund_amount)
    background.add_task(svc.resume_workflow, db, ex["_id"], payload)
    return execution_out(ex, ticket_id, created=False)
