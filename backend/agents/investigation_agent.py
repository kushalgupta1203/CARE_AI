"""Investigation agent: gathers customer and history facts through guarded tools.
Fully deterministic, no LLM."""

from __future__ import annotations

from typing import Any

from backend.agents.budget import ExecutionBudget
from backend.agents.context import AgentContext
from backend.tools.registry import ToolError, invoke_tool
from backend.workflows.state import GrievanceState

_FINAL = {"resolved", "closed", "rejected"}


def investigation_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget
) -> dict[str, Any]:
    category = state.get("classification", {}).get("category")
    try:
        profile = invoke_tool("investigation", "get_customer_profile", ctx,
                              customer_id=state["customer_id"])
        history = invoke_tool("investigation", "get_customer_history", ctx,
                              customer_id=state["customer_id"], exclude_ticket=state["ticket_id"])
    except ToolError:
        return {
            "investigation": {"available": False, "notes": ["Customer data unavailable"]},
            "degraded": [*state.get("degraded", []), "investigation:tools_unavailable"],
        }

    repeat = sum(1 for h in history if h["category"] == category)
    open_cases = sum(1 for h in history if h["status"] not in _FINAL)
    refunds = sum(1 for h in history if h.get("resolution_action") == "refund")
    notes = []
    if repeat >= 2:
        notes.append(f"{repeat} earlier grievances in the same category")
    if refunds >= 2:
        notes.append(f"{refunds} previous refunds granted")
    if open_cases:
        notes.append(f"{open_cases} other open grievance(s)")
    return {
        "investigation": {
            "available": True,
            "account_age_days": profile["account_age_days"],
            "previous_grievances": len(history),
            "repeat_count": repeat,
            "open_cases": open_cases,
            "previous_refunds": refunds,
            "history": history,
            "notes": notes,
        }
    }
