"""Tool guardrails: per-agent allow-lists and hard limits on sensitive actions.

Agents can only *recommend*. Anything that changes money, permissions or records is
either absent from every allow-list or gated behind an authenticated human approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.core.config import Settings, get_settings
from backend.core.exceptions import CareAIError
from backend.observability import metrics
from backend.observability.logging import get_logger

logger = get_logger(__name__)


class ToolDenied(CareAIError):
    """An agent tried to use a tool it is not permitted to use."""


# Read-only and recommend-only tools, granted per agent. Anything not listed is denied.
TOOL_ALLOWLIST: dict[str, frozenset[str]] = {
    "intake": frozenset(),
    "classification": frozenset(),
    "investigation": frozenset({"get_customer_profile", "get_customer_history"}),
    "knowledge": frozenset({"search_policies"}),
    "resolution": frozenset({"search_policies", "get_customer_history"}),
    "compliance": frozenset({"search_policies"}),
    "communication": frozenset(),
    "escalation": frozenset({"recommend_escalation"}),
}

# Never available to any agent, regardless of allow-list mistakes.
FORBIDDEN_TOOLS = frozenset(
    {
        "approve_refund",
        "execute_refund",
        "issue_payment",
        "delete_grievance",
        "delete_user",
        "change_role",
        "change_permissions",
        "update_user",
        "send_email_unreviewed",
    }
)


def authorize_tool(agent: str, tool: str) -> None:
    """Raise ``ToolDenied`` unless ``agent`` may call ``tool``."""
    if tool in FORBIDDEN_TOOLS:
        logger.warning("tool_forbidden", agent=agent, tool=tool)
        metrics.GUARDRAIL_BLOCKS.labels("tool", "forbidden").inc()
        raise ToolDenied(f"Tool '{tool}' is forbidden for all agents")
    if tool not in TOOL_ALLOWLIST.get(agent, frozenset()):
        logger.warning("tool_not_allowed", agent=agent, tool=tool)
        metrics.GUARDRAIL_BLOCKS.labels("tool", "not_allowed").inc()
        raise ToolDenied(f"Agent '{agent}' is not permitted to use tool '{tool}'")


@dataclass(frozen=True)
class RefundAssessment:
    amount: float
    can_recommend: bool          # agents may always recommend (never execute)
    requires_admin: bool         # above the automatic limit
    reason: str


def assess_refund(amount: float | None, settings: Settings | None = None) -> RefundAssessment:
    """Classify a recommended refund against ``REFUND_AUTO_LIMIT``.

    No refund is ever executed by an agent. Amounts above the limit additionally need
    an *admin* (not just a support agent) to approve.
    """
    settings = settings or get_settings()
    value = float(amount or 0)
    if value < 0:
        return RefundAssessment(value, False, False, "negative refund amount")
    if value > settings.refund_auto_limit:
        return RefundAssessment(value, True, True, f"above limit {settings.refund_auto_limit:g}")
    return RefundAssessment(value, True, False, "within limit")


def require_human_approval(approval: dict[str, Any] | None) -> dict[str, Any]:
    """Gate for any state-changing step. Needs an approval made by an authenticated
    support agent or admin. The LLM's opinion is never consulted."""
    if not approval or approval.get("decision") != "approved":
        raise ToolDenied("Action requires explicit human approval")
    if not approval.get("decided_by") or approval.get("approver_role") not in {
        "support_agent",
        "admin",
    }:
        raise ToolDenied("Approval must come from an authenticated support agent or admin")
    return approval
