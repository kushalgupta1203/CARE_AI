"""Escalation agent: deterministic detection of unresolved or high-risk cases."""

from __future__ import annotations

from typing import Any

from backend.agents.budget import ExecutionBudget
from backend.agents.context import AgentContext
from backend.tools.registry import invoke_tool
from backend.workflows.state import GrievanceState

LOW_CLASSIFICATION_CONFIDENCE = 0.5
REPEAT_THRESHOLD = 3
REOPEN_THRESHOLD = 2


def escalation_reasons(state: GrievanceState) -> list[str]:
    """Pure function over state, also used by routing edges."""
    reasons: list[str] = []
    if state.get("input_flagged"):
        reasons.append("possible prompt-injection in customer text")
    if state.get("risk_flags"):
        reasons.append("escalation policy: " + ", ".join(state["risk_flags"]) + " content")
    cls = state.get("classification")
    if cls:
        if cls["confidence"] < LOW_CLASSIFICATION_CONFIDENCE:
            reasons.append(f"low classification confidence ({cls['confidence']:.2f})")
        if cls["severity"] == "critical" or cls["priority"] == "critical":
            reasons.append("critical severity or priority")
    inv = state.get("investigation") or {}
    if inv.get("repeat_count", 0) >= REPEAT_THRESHOLD:
        reasons.append(f"repeat issue ({inv['repeat_count']} earlier in same category)")
    if state.get("reopen_count", 0) >= REOPEN_THRESHOLD:
        reasons.append("grievance reopened multiple times")
    if "proposal" in state:
        proposal = state["proposal"]
        if proposal is None:
            reasons.append("no resolution could be generated")
        elif proposal["action"] == "escalate":
            reasons.append("resolution agent recommends escalation")
    compliance = state.get("compliance")
    if compliance and not compliance["passed"]:
        reasons.append("compliance check failed: " + "; ".join(compliance["issues"][:3]))
    if state.get("error"):
        reasons.append(f"workflow error: {state['error']}")
    return reasons


def escalation_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget
) -> dict[str, Any]:
    reasons = escalation_reasons(state) or ["routed for manual review"]
    rec = invoke_tool("escalation", "recommend_escalation", ctx, reasons=reasons)
    return {"escalation": rec}
