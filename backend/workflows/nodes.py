"""LangGraph nodes.

Every node except ``await_approval`` goes through ``_wrap``, which enforces the
execution budget, times the step, records a trace entry and converts unexpected
failures into ``state["error"]`` so conditional edges can escalate instead of crashing.

``await_approval`` is deliberately a bare ``interrupt()``: on resume LangGraph re-runs
the interrupted node from its start, so no side effect may live there.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from langgraph.types import interrupt
from pymongo.database import Database

from backend.agents.budget import BudgetExceeded, ExecutionBudget
from backend.agents.classification_agent import classification_agent
from backend.agents.communication_agent import communication_agent
from backend.agents.compliance_agent import compliance_agent
from backend.agents.context import AgentContext
from backend.agents.escalation_agent import escalation_agent
from backend.agents.intake_agent import intake_agent
from backend.agents.investigation_agent import investigation_agent
from backend.agents.knowledge_agent import knowledge_agent
from backend.agents.llm_factory import LLMUnavailable, StructuredLLM
from backend.agents.resolution_agent import reflection_agent, resolution_agent
from backend.core.config import Settings
from backend.core.exceptions import ValidationFailure
from backend.guardrails.tool_guard import ToolDenied, require_human_approval
from backend.models.grievance import ProposedResolution, Status
from backend.observability.logging import get_logger
from backend.services import grievance_service as gs
from backend.workflows.state import GrievanceState

logger = get_logger(__name__)

NodeFn = Callable[[GrievanceState, AgentContext, ExecutionBudget], dict[str, Any]]
_BULKY = {"budget", "trace", "retrieval", "investigation"}
_FINAL_STATUSES = {Status.RESOLVED.value, Status.CLOSED.value, Status.REJECTED.value}


class NullLLM:
    """Used after a workflow error so notifications use fixed templates only."""

    def structured(self, *_args: Any, **_kwargs: Any) -> Any:
        raise LLMUnavailable("LLM disabled for this step")


@dataclass
class GraphDeps:
    db: Database
    llm: StructuredLLM
    settings: Settings


def _brief(update: dict[str, Any]) -> dict[str, Any]:
    """Compact, log-safe summary of a node's output for the trace."""
    out: dict[str, Any] = {}
    for key, value in update.items():
        if key in _BULKY:
            continue
        text = repr(value)
        out[key] = value if len(text) <= 300 else text[:300] + "..."
    if "retrieval" in update:
        r = update["retrieval"]
        out["retrieval"] = {"sufficient": r["sufficient"], "confidence": round(r["confidence"], 3),
                            "sources": [c["title"] for c in r["citations"]]}
    if "investigation" in update:
        inv = update["investigation"]
        out["investigation"] = {k: inv.get(k) for k in ("available", "repeat_count", "open_cases", "notes")}
    return out


_ALWAYS_RUN = {"escalate", "ask_info", "notify_resolved", "notify_rejected", "notify_escalated",
               "notify_info"}


def _wrap(name: str, fn: NodeFn, deps: GraphDeps) -> Callable[[GrievanceState], dict[str, Any]]:
    def node(state: GrievanceState) -> dict[str, Any]:
        budget = ExecutionBudget.from_dict(state["budget"])
        ctx = AgentContext(db=deps.db, llm=deps.llm, settings=deps.settings)
        calls0, tokens0 = budget.llm_calls, budget.tokens
        started = time.perf_counter()
        error: str | None = None
        try:
            budget.step(enforce=name not in _ALWAYS_RUN)
            update = fn(state, ctx, budget)
        except BudgetExceeded as exc:
            error, update = f"budget_exceeded:{exc.limit}", {}
        except (ToolDenied, ValidationFailure) as exc:
            error, update = f"{name}:{type(exc).__name__}", {}
            logger.warning("node_blocked", node=name, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - any failure must route to a human
            error, update = f"{name}:{type(exc).__name__}", {}
            logger.error("node_failed", node=name, error=type(exc).__name__)
        elapsed = time.perf_counter() - started
        budget.add_time(elapsed)
        if error:
            update["error"] = error
        update["budget"] = budget.to_dict()
        update["trace"] = [{
            "node": name,
            "at": datetime.now(UTC).isoformat(),
            "duration_ms": round(elapsed * 1000, 1),
            "llm_calls": budget.llm_calls - calls0,
            "tokens": budget.tokens - tokens0,
            "tools": list(ctx.tool_log),
            "error": error,
            "output": _brief({k: v for k, v in update.items() if k not in {"error"}}),
        }]
        return update

    node.__name__ = name
    return node


# ---- side-effect nodes (all idempotent) -------------------------------------------------------
def _grievance(deps_db: Database, state: GrievanceState) -> dict[str, Any]:
    g = deps_db.grievances.find_one({"_id": ObjectId(state["grievance_id"])})
    if g is None:
        raise ValidationFailure("Grievance no longer exists")
    return g


def _request_approval(deps: GraphDeps) -> NodeFn:
    def fn(state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget) -> dict[str, Any]:
        """Persist the *proposal* and open a pending approval. Nothing is executed."""
        db = deps.db
        g = _grievance(db, state)
        proposal = state["proposal"]
        if g["status"] != Status.PENDING_APPROVAL.value:
            gs.propose_resolution(db, None, g, ProposedResolution(
                action=proposal["action"], summary=proposal["summary"],
                refund_amount=proposal.get("refund_amount"), citations=proposal.get("citations", []),
                confidence=proposal.get("confidence"),
            ))
        gs.set_workflow_active(db, g["_id"], True)
        execution_id = ObjectId(state["execution_id"])
        if not db.agent_approvals.find_one({"execution_id": execution_id, "decision": "pending"}):
            db.agent_approvals.insert_one({
                "grievance_id": g["_id"], "execution_id": execution_id,
                "proposed_action": {k: proposal.get(k) for k in
                                    ("action", "summary", "refund_amount", "confidence", "policy_basis")},
                "requires_admin": state["compliance"]["requires_admin"],
                "decision": "pending", "decided_by": None, "decided_at": None, "comment": None,
                "modified_action": None, "created_at": datetime.now(UTC),
            })
        return {"approval_status": "pending"}
    return fn


def _execute(deps: GraphDeps) -> NodeFn:
    def fn(state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget) -> dict[str, Any]:
        """Record the approved resolution. Requires an authenticated human approval, which
        is re-verified against the database rather than trusted from the resume payload."""
        db = deps.db
        approval = require_human_approval(state.get("approval"))
        approver = db.users.find_one({"_id": ObjectId(approval["decided_by"]), "is_active": True})
        if not approver or approver["role"] != approval["approver_role"]:
            raise ToolDenied("Approver could not be verified")
        g = _grievance(db, state)
        already = (g["status"] == Status.RESOLVED.value
                   and (g.get("actual_resolution") or {}).get("approved_by") == approver["_id"])
        amount = approval.get("refund_amount")
        if not already and amount and not (g.get("proposed_resolution") or {}).get("refund_amount"):
            # The approver supplied the amount. decide_resolution re-checks the limit by role.
            db.grievances.update_one({"_id": g["_id"]},
                                     {"$set": {"proposed_resolution.refund_amount": float(amount)}})
            g = _grievance(db, state)
        if not already:  # idempotent: a retry never records the resolution twice
            gs.decide_resolution(db, approver, g, True, approval.get("comment"), deps.settings)
        gs.set_workflow_active(db, g["_id"], False)
        return {"executed": True, "outcome": "resolved"}
    return fn


def _reject(deps: GraphDeps) -> NodeFn:
    def fn(state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget) -> dict[str, Any]:
        db = deps.db
        approval = require_human_approval({**state["approval"], "decision": "approved"})
        approver = db.users.find_one({"_id": ObjectId(approval["decided_by"]), "is_active": True})
        if not approver or approver["role"] != approval["approver_role"]:
            raise ToolDenied("Approver could not be verified")
        g = _grievance(db, state)
        if g["status"] == Status.PENDING_APPROVAL.value:
            gs.decide_resolution(db, approver, g, False, approval.get("comment"), deps.settings)
        gs.set_workflow_active(db, g["_id"], False)
        return {"outcome": "rejected"}
    return fn


def _escalate(deps: GraphDeps) -> NodeFn:
    def fn(state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget) -> dict[str, Any]:
        update = escalation_agent(state, ctx, budget)
        reasons = update["escalation"]["reasons"]
        db = deps.db
        g = _grievance(db, state)
        if g["status"] not in _FINAL_STATUSES | {Status.ESCALATED.value}:
            try:
                gs.escalate(db, None, g, "AI workflow: " + "; ".join(reasons)[:450])
            except ValidationFailure:
                update["degraded"] = [*state.get("degraded", []), "escalate:invalid_transition"]
        gs.set_workflow_active(db, g["_id"], False)
        return {**update, "outcome": "escalated"}
    return fn


def _ask_info(deps: GraphDeps) -> NodeFn:
    def fn(state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget) -> dict[str, Any]:
        g = _grievance(deps.db, state)
        if g["status"] == Status.UNDER_REVIEW.value:
            gs.system_transition(deps.db, g, Status.AWAITING_CUSTOMER,
                                 "More information needed from customer")
        return {"outcome": "awaiting_customer"}
    return fn


def _notify(deps: GraphDeps, kind: str) -> NodeFn:
    def fn(state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget) -> dict[str, Any]:
        """Draft (guarded) and post the customer message exactly once."""
        if state.get("message_posted"):
            return {}
        if state.get("error"):  # something already failed: fixed templates only
            ctx.llm = NullLLM()
        update = communication_agent(state, ctx, budget, kind)
        g = _grievance(deps.db, state)
        gs.add_system_message(deps.db, g, update["customer_message"])
        return {**update, "message_posted": True}
    return fn


def _await_approval(state: GrievanceState) -> dict[str, Any]:
    """Pause until an authenticated human decides. Resume value comes from the API."""
    proposal = state["proposal"]
    decision = interrupt({
        "ticket_id": state["ticket_id"],
        "execution_id": state.get("execution_id"),
        "action": proposal["action"],
        "refund_amount": proposal.get("refund_amount"),
        "requires_admin": state["compliance"]["requires_admin"],
    })
    return {"approval": decision, "approval_status": decision.get("decision", "rejected")}


def build_nodes(deps: GraphDeps) -> dict[str, Callable[[GrievanceState], dict[str, Any]]]:
    w = lambda name, fn: _wrap(name, fn, deps)
    return {
        "intake": w("intake", intake_agent),
        "classification": w("classification", classification_agent),
        "investigation": w("investigation", investigation_agent),
        "knowledge": w("knowledge", knowledge_agent),
        "resolution": w("resolution", resolution_agent),
        "reflection": w("reflection", reflection_agent),
        "compliance": w("compliance", compliance_agent),
        "request_approval": w("request_approval", _request_approval(deps)),
        "await_approval": _await_approval,
        "execute": w("execute", _execute(deps)),
        "reject": w("reject", _reject(deps)),
        "escalate": w("escalate", _escalate(deps)),
        "ask_info": w("ask_info", _ask_info(deps)),
        "notify_resolved": w("notify_resolved", _notify(deps, "resolved")),
        "notify_rejected": w("notify_rejected", _notify(deps, "rejected")),
        "notify_escalated": w("notify_escalated", _notify(deps, "escalated")),
        "notify_info": w("notify_info", _notify(deps, "info_request")),
    }
