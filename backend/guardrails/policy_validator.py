"""Deterministic policy checks on a proposed resolution.

These run alongside the LLM compliance agent. The deterministic rules are the source
of truth: the LLM can add concerns but can never override a failed rule.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.core.config import Settings, get_settings
from backend.guardrails.tool_guard import assess_refund

RESOLUTION_ACTIONS = frozenset(
    {"refund", "replacement", "repair", "credit", "apology", "information", "escalate"}
)
# Actions that grant something of value must be backed by retrieved policy text.
EVIDENCE_REQUIRED = frozenset({"refund", "replacement", "repair", "credit"})
MIN_RESOLUTION_CONFIDENCE = 0.5


@dataclass
class PolicyCheck:
    passed: bool = True
    issues: list[str] = field(default_factory=list)
    requires_admin: bool = False
    needs_human_review: bool = False

    def fail(self, issue: str, *, human: bool = False) -> None:
        self.passed = False
        self.issues.append(issue)
        self.needs_human_review = self.needs_human_review or human


def validate_resolution(
    proposal: dict[str, Any],
    *,
    citations: list[dict[str, Any]],
    retrieval_sufficient: bool,
    settings: Settings | None = None,
) -> PolicyCheck:
    settings = settings or get_settings()
    check = PolicyCheck()
    action = str(proposal.get("action", "")).lower()

    if action not in RESOLUTION_ACTIONS:
        check.fail(f"unknown action '{action}'", human=True)
        return check

    amount = proposal.get("refund_amount")
    if action == "refund":
        if not amount:
            # The system holds no order values, so the model cannot know the amount. The
            # human approver must enter it (enforced when the decision is recorded).
            check.needs_human_review = True
        else:
            refund = assess_refund(amount, settings)
            if not refund.can_recommend:
                check.fail(refund.reason)
            if refund.requires_admin:
                check.requires_admin = True
                check.needs_human_review = True
    elif amount:
        check.fail("refund_amount is only valid for refund actions")

    if action in EVIDENCE_REQUIRED and (not retrieval_sufficient or not citations):
        check.fail("no supporting policy found for this action", human=True)

    confidence = proposal.get("confidence")
    if confidence is not None and confidence < MIN_RESOLUTION_CONFIDENCE:
        check.fail(f"confidence {confidence:.2f} below {MIN_RESOLUTION_CONFIDENCE}", human=True)

    if not str(proposal.get("summary", "")).strip():
        check.fail("missing resolution summary")
    return check
