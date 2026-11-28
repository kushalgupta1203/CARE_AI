"""Knowledge agent: retrieves policy evidence (RAG) with citations. Deterministic."""

from __future__ import annotations

from typing import Any

from backend.agents.budget import ExecutionBudget
from backend.agents.context import AgentContext
from backend.tools.registry import ToolError, invoke_tool
from backend.workflows.state import GrievanceState


def knowledge_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget
) -> dict[str, Any]:
    category = state.get("classification", {}).get("category", "")
    query = f"{category} {state['subject']} {state['intake']['summary']}".strip()
    try:
        result = invoke_tool("knowledge", "search_policies", ctx, query=query)
    except ToolError:
        result = {"sufficient": False, "confidence": 0.0, "reason": "policy search unavailable",
                  "citations": [], "context": ""}
        degraded = [*state.get("degraded", []), "knowledge:search_unavailable"]
    else:
        degraded = state.get("degraded", [])
    return {
        "retrieval": result,
        "confidence": {**state.get("confidence", {}), "retrieval": result["confidence"]},
        "degraded": degraded,
    }
