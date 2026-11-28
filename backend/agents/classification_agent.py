"""Classification agent: category, severity, priority with a confidence score."""

from __future__ import annotations

from typing import Any

from backend.agents import prompts
from backend.agents.budget import ExecutionBudget
from backend.agents.context import AgentContext
from backend.agents.llm_factory import LLMUnavailable
from backend.agents.schemas import ClassificationResult
from backend.guardrails.input_guard import wrap_untrusted
from backend.models.grievance import CATEGORIES
from backend.workflows.state import GrievanceState

FALLBACK_CONFIDENCE = 0.3  # deliberately low so rule-based results go to a human


def _rule_based(state: GrievanceState) -> dict[str, Any]:
    hint = (state.get("category_hint") or "other").lower()
    return {
        "category": hint if hint in CATEGORIES else "other",
        "severity": "moderate",
        "priority": "medium",
        "confidence": FALLBACK_CONFIDENCE,
        "reasoning": "Rule-based fallback: LLM unavailable, using the customer's category.",
    }


def classification_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget
) -> dict[str, Any]:
    user = (
        f"Customer-selected category: {state.get('category_hint')}\n"
        f"Summary: {state['intake']['summary']}\n"
        f"{wrap_untrusted(state['subject'] + chr(10) + state['description'])}"
    )
    update: dict[str, Any] = {}
    try:
        r = ctx.llm.structured(ClassificationResult, prompts.CLASSIFICATION, user, budget, "classification")
        classification = r.model_dump()
    except LLMUnavailable:
        classification = _rule_based(state)
        update["degraded"] = [*state.get("degraded", []), "classification:rules"]
    update["classification"] = classification
    update["confidence"] = {**state.get("confidence", {}), "classification": classification["confidence"]}
    return update
