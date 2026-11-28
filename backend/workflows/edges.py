"""Conditional routing between nodes. Pure functions of the state.

Any ``state["error"]`` routes to ``escalate`` so a failure always ends with a human.
"""

from __future__ import annotations

from backend.agents.escalation_agent import escalation_reasons
from backend.workflows.state import GrievanceState


def after_intake(state: GrievanceState) -> str:
    if state.get("error") or state.get("input_flagged") or state.get("risk_flags"):
        return "escalate"
    if not state["intake"]["complete"]:
        return "ask_info"
    return "classification"


def after_classification(state: GrievanceState) -> str:
    # Low confidence, critical severity, etc. go straight to a human.
    if state.get("error") or escalation_reasons(state):
        return "escalate"
    return "investigation"


def after_resolution(state: GrievanceState) -> str:
    proposal = state.get("proposal")
    if state.get("error") or proposal is None or proposal["action"] == "escalate":
        return "escalate"
    return "reflection"


def after_compliance(state: GrievanceState) -> str:
    if state.get("error") or not state["compliance"]["passed"]:
        return "escalate"
    return "request_approval"


def after_approval(state: GrievanceState) -> str:
    status = state.get("approval_status")
    if status == "approved":
        return "execute"
    if status == "rejected":
        return "reject"
    return "escalate"


def or_escalate(next_node: str):
    """Edge factory for nodes with a single happy-path successor."""

    def edge(state: GrievanceState) -> str:
        return "escalate" if state.get("error") else next_node

    edge.__name__ = f"to_{next_node}"
    return edge
