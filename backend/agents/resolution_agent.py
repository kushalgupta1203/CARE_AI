"""Resolution agent (recommend) and reflection step (self-critique).

Neither executes anything. The proposal carries citations taken from the retrieval
result, never from LLM output, so sources cannot be fabricated.
"""

from __future__ import annotations

from typing import Any

from backend.agents import prompts
from backend.agents.budget import ExecutionBudget
from backend.agents.context import AgentContext
from backend.agents.llm_factory import LLMUnavailable
from backend.agents.schemas import Reflection, ResolutionProposal
from backend.guardrails.input_guard import wrap_untrusted
from backend.workflows.state import GrievanceState

_SNIPPET = 400


def _citations(state: GrievanceState) -> list[dict[str, Any]]:
    return [
        {k: c[k] for k in ("title", "doc_type", "version", "page", "score", "chunk_id")}
        | {"text": c["text"][:_SNIPPET]}
        for c in state.get("retrieval", {}).get("citations", [])
    ]


def _case_brief(state: GrievanceState) -> str:
    cls, inv = state["classification"], state.get("investigation", {})
    return (
        f"Category: {cls['category']} | severity: {cls['severity']} | priority: {cls['priority']}\n"
        f"Order reference: {state.get('order_reference') or 'not provided'}\n"
        f"Case summary: {state['intake']['summary']}\n"
        f"Customer history notes: {'; '.join(inv.get('notes', [])) or 'none'}\n"
        f"{wrap_untrusted(state['description'])}\n\n"
        f"POLICY EXCERPTS:\n{state['retrieval']['context']}"
    )


def resolution_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget
) -> dict[str, Any]:
    retrieval = state["retrieval"]
    citations = _citations(state)
    if not retrieval["sufficient"]:
        # No evidence: do not let the LLM improvise. Hand the case to a human.
        proposal = {
            "action": "escalate",
            "summary": "No relevant policy was found for this grievance. Human review required.",
            "refund_amount": None,
            "confidence": 0.2,
            "policy_basis": "",
            "citations": [],
        }
        return {"proposal": proposal,
                "confidence": {**state.get("confidence", {}), "resolution": 0.2}}
    try:
        r = ctx.llm.structured(ResolutionProposal, prompts.RESOLUTION, _case_brief(state), budget,
                               "resolution")
    except LLMUnavailable:
        return {"proposal": None, "degraded": [*state.get("degraded", []), "resolution:llm_unavailable"]}
    proposal = {**r.model_dump(), "citations": citations}
    if proposal["action"] == "refund" and not proposal["refund_amount"]:
        proposal["refund_amount"] = None  # 0 means "unknown": the approver sets the amount
    return {"proposal": proposal,
            "confidence": {**state.get("confidence", {}), "resolution": r.confidence}}


def reflection_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget
) -> dict[str, Any]:
    """The agent critiques its own recommendation before compliance."""
    proposal = state["proposal"]
    user = (
        f"{_case_brief(state)}\n\nPROPOSED RESOLUTION:\n"
        f"action={proposal['action']}; refund_amount={proposal.get('refund_amount')}; "
        f"summary={proposal['summary']}; basis={proposal.get('policy_basis', '')}"
    )
    try:
        r = ctx.llm.structured(Reflection, prompts.REFLECTION, user, budget, "reflection")
    except LLMUnavailable:
        return {"reflection": {"acceptable": True, "skipped": True, "critique": "reflection unavailable"},
                "degraded": [*state.get("degraded", []), "reflection:skipped"]}

    update: dict[str, Any] = {
        "reflection": {"acceptable": r.acceptable, "critique": r.critique, "revised": False}
    }
    if not r.acceptable and r.revised is not None:
        update["proposal"] = {**r.revised.model_dump(), "citations": proposal.get("citations", [])}
        update["reflection"]["revised"] = True
        update["confidence"] = {**state.get("confidence", {}), "resolution": r.revised.confidence}
    return update
