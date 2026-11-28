"""Intake agent: input guardrails, completeness validation, neutral summary.

Hybrid: deterministic checks first; the LLM runs only on text that passed the
prompt-injection guard.
"""

from __future__ import annotations

from typing import Any

from backend.agents import prompts
from backend.agents.budget import ExecutionBudget
from backend.agents.context import AgentContext
from backend.agents.llm_factory import LLMUnavailable
from backend.agents.schemas import IntakeResult
from backend.guardrails.input_guard import check_input, detect_high_risk, wrap_untrusted
from backend.workflows.state import GrievanceState

_ORDER_REF_CATEGORIES = {"refund", "delivery", "product_defect", "warranty", "billing"}
MIN_WORDS = 5


def intake_agent(state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget) -> dict[str, Any]:
    subject, description = state["subject"], state["description"]
    check = check_input(f"{subject}\n\n{description}")
    update: dict[str, Any] = {"input_flagged": check.flagged, "input_reasons": check.reasons}

    if check.flagged:
        # Raw text is never sent to the LLM. A human reviews the case.
        update["intake"] = {
            "complete": True,
            "missing_information": [],
            "summary": "Customer text withheld from automated analysis pending safety review.",
        }
        return update

    risks = detect_high_risk(f"{subject}\n{description}")
    if risks:
        # Safety, legal, fraud and manager requests go to a senior person regardless of how
        # complete the report is. No LLM call is needed to decide that.
        update["risk_flags"] = risks
        update["intake"] = {
            "complete": True,
            "missing_information": [],
            "summary": f"High-risk content detected ({', '.join(risks)}); routed to a human.",
        }
        return update

    words = len(description.split())
    missing: list[str] = []
    if words < MIN_WORDS:
        missing.append("a more detailed description of the problem")
    if not state.get("order_reference") and state.get("category_hint") in _ORDER_REF_CATEGORIES:
        missing.append("your order or reference number")

    user = (
        f"Customer-selected category: {state.get('category_hint')}\n"
        f"Order reference: {state.get('order_reference') or 'not provided'}\n"
        f"{wrap_untrusted(f'Subject: {subject}{chr(10)}{check.text}')}"
    )
    try:
        result = ctx.llm.structured(IntakeResult, prompts.INTAKE, user, budget, "intake")
        complete = result.complete and words >= MIN_WORDS
        summary = result.summary
        for item in result.missing_information:
            if item not in missing:
                missing.append(item)
    except LLMUnavailable:
        complete = words >= MIN_WORDS
        summary = subject[:300]
        update["degraded"] = [*state.get("degraded", []), "intake:rules"]

    update["intake"] = {"complete": complete, "missing_information": missing, "summary": summary}
    return update
