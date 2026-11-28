"""Compliance agent: deterministic policy rules plus an LLM policy review.

The deterministic result is authoritative. The LLM can only add concerns.
"""

from __future__ import annotations

from typing import Any

from backend.agents import prompts
from backend.agents.budget import ExecutionBudget
from backend.agents.context import AgentContext
from backend.agents.llm_factory import LLMUnavailable
from backend.agents.schemas import ComplianceReview
from backend.guardrails.policy_validator import EVIDENCE_REQUIRED, validate_resolution
from backend.workflows.state import GrievanceState


def compliance_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget
) -> dict[str, Any]:
    proposal = state["proposal"]
    retrieval = state["retrieval"]
    det = validate_resolution(
        proposal,
        citations=proposal.get("citations", []),
        retrieval_sufficient=retrieval["sufficient"],
        settings=ctx.settings,
    )
    result = {
        "passed": det.passed,
        "issues": list(det.issues),
        "requires_admin": det.requires_admin,
        "needs_human_review": det.needs_human_review,
        "llm_reviewed": False,
    }
    update: dict[str, Any] = {"compliance": result}

    if det.passed and proposal["action"] in EVIDENCE_REQUIRED:
        user = (
            f"Case summary: {state['intake']['summary']}\n"
            f"PROPOSED: action={proposal['action']}; refund_amount={proposal.get('refund_amount')}; "
            f"summary={proposal['summary']}\n\nPOLICY EXCERPTS:\n{retrieval['context']}"
        )
        try:
            review = ctx.llm.structured(ComplianceReview, prompts.COMPLIANCE, user, budget, "compliance")
            result["llm_reviewed"] = True
            if not review.compliant:
                result["passed"] = False
                result["needs_human_review"] = True
                result["issues"].extend(f"llm: {c}" for c in review.concerns or ["not compliant"])
        except LLMUnavailable:
            result["needs_human_review"] = True
            result["issues"].append("llm policy review unavailable")
            update["degraded"] = [*state.get("degraded", []), "compliance:llm_review_skipped"]
    return update
