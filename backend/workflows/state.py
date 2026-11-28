"""Typed shared state for the grievance workflow (LangGraph StateGraph).

Everything here must be JSON/BSON-serialisable so it can be checkpointed in MongoDB.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class GrievanceState(TypedDict, total=False):
    # ---- ticket data (set once at start) ----
    grievance_id: str
    ticket_id: str
    customer_id: str
    customer_email: str
    category_hint: str          # category chosen by the customer
    subject: str
    description: str
    order_reference: str | None
    reopen_count: int

    # ---- input guard ----
    input_flagged: bool
    input_reasons: list[str]

    # ---- agent outputs ----
    intake: dict[str, Any]            # complete, missing_information, summary
    risk_flags: list[str]             # safety | legal | fraud | manager_request (deterministic)
    classification: dict[str, Any]    # category, severity, priority, confidence, reasoning
    investigation: dict[str, Any]     # profile, history, repeat_count, open_count, notes
    retrieval: dict[str, Any]         # sufficient, confidence, reason, citations, context
    proposal: dict[str, Any] | None   # action, summary, refund_amount, confidence, citations
    reflection: dict[str, Any]        # acceptable, critique, revised
    compliance: dict[str, Any]        # passed, issues, requires_admin, needs_human_review
    escalation: dict[str, Any]        # escalate, reasons
    customer_message: str
    message_violations: list[str]

    # ---- human approval ----
    approval_status: str              # none | pending | approved | rejected
    approval: dict[str, Any] | None   # decision, decided_by, approver_role, comment, decided_at

    # ---- control ----
    confidence: dict[str, float]      # classification / retrieval / resolution
    budget: dict[str, Any]
    outcome: str                      # resolved | rejected | escalated | awaiting_customer | failed
    error: str | None
    degraded: list[str]               # fallbacks used, e.g. "classification:rules"
    idempotency_key: str
    executed: bool

    # append-only step log (reducer concatenates lists returned by nodes)
    trace: Annotated[list[dict[str, Any]], operator.add]
    execution_id: str
    message_posted: bool
