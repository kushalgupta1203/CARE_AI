"""Communication agent: drafts the customer-facing message.

The LLM sees no raw customer text, only the ticket ID, the outcome type and the
amounts it is allowed to mention. Every draft passes the output guard; after a failed
retry a fixed safe template is used.
"""

from __future__ import annotations

from typing import Any

from backend.agents import prompts
from backend.agents.budget import BudgetExceeded, ExecutionBudget
from backend.agents.context import AgentContext
from backend.agents.llm_factory import LLMUnavailable
from backend.agents.schemas import CustomerMessage
from backend.guardrails.output_guard import check_customer_message
from backend.observability import metrics
from backend.workflows.state import GrievanceState

KINDS = ("resolved", "rejected", "escalated", "info_request")

_TEMPLATES = {
    "resolved": (
        "Thank you for your patience. Your case {ticket} has been reviewed and a "
        "resolution ({action}) has been approved. Our team will follow up with the next steps."
    ),
    "rejected": (
        "Thank you for your patience. Your case {ticket} is still under review and a member of "
        "our team will be in touch if we need anything further."
    ),
    "escalated": (
        "Thank you for reaching out. Your case {ticket} has been passed to a senior member of "
        "our team who will review it personally."
    ),
    "info_request": (
        "Thank you for contacting us about case {ticket}. To continue we need a little more "
        "information from you: {missing}. Please reply to this ticket with those details."
    ),
}


def _template(kind: str, state: GrievanceState) -> str:
    missing = ", ".join(state.get("intake", {}).get("missing_information", [])) or "more details"
    action = (state.get("proposal") or {}).get("action", "resolution")
    return _TEMPLATES[kind].format(ticket=state["ticket_id"], action=action, missing=missing)


def communication_agent(
    state: GrievanceState, ctx: AgentContext, budget: ExecutionBudget, kind: str
) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unknown message kind: {kind}")
    proposal = state.get("proposal") or {}
    amount = proposal.get("refund_amount") or (state.get("approval") or {}).get("refund_amount")
    amounts = [amount] if kind == "resolved" and amount else []
    emails = [state["customer_email"]] if state.get("customer_email") else []

    # Safety review pending or flagged text: use the fixed template, no LLM.
    if state.get("input_flagged"):
        return {"customer_message": _template(kind, state), "message_violations": []}

    brief = (
        f"message_type: {kind}\nticket_id: {state['ticket_id']}\n"
        f"approved_action: {proposal.get('action') if kind == 'resolved' else 'n/a'}\n"
        f"allowed_amounts: {amounts or 'none'}\n"
        f"information_needed: {state.get('intake', {}).get('missing_information', []) if kind == 'info_request' else 'n/a'}"
    )
    violations: list[str] = []
    feedback = ""
    for _ in range(2):
        try:
            draft = ctx.llm.structured(
                CustomerMessage, prompts.COMMUNICATION, brief + feedback, budget, "communication"
            ).message
        except BudgetExceeded:
            break
        except LLMUnavailable:
            return {"customer_message": _template(kind, state), "message_violations": [],
                    "degraded": [*state.get("degraded", []), "communication:template"]}
        check = check_customer_message(draft, approved_amounts=amounts, allowed_emails=emails)
        if check.ok:
            return {"customer_message": draft, "message_violations": []}
        violations = check.violations
        for v in violations:
            metrics.GUARDRAIL_BLOCKS.labels("output", v).inc()
        feedback = f"\n\nYour previous draft violated these rules: {', '.join(violations)}. Rewrite it."
    return {"customer_message": _template(kind, state), "message_violations": violations,
            "degraded": [*state.get("degraded", []), "communication:template"]}
