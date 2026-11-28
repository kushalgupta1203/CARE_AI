"""Pydantic models and state rules for grievances."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from bson import ObjectId
from pydantic import BaseModel, Field


class Status(StrEnum):
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    AWAITING_CUSTOMER = "awaiting_customer"
    PENDING_APPROVAL = "pending_approval"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"
    REOPENED = "reopened"
    REJECTED = "rejected"


class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Severity(StrEnum):
    MINOR = "minor"
    MODERATE = "moderate"
    MAJOR = "major"
    CRITICAL = "critical"


class MessageType(StrEnum):
    PUBLIC = "public"
    INTERNAL_NOTE = "internal_note"


# Allowed manual status transitions (staff). Customer-driven moves (reopen,
# replying to an information request) are handled separately in the service.
TRANSITIONS: dict[Status, set[Status]] = {
    Status.SUBMITTED: {Status.UNDER_REVIEW, Status.ESCALATED, Status.REJECTED},
    Status.UNDER_REVIEW: {
        Status.AWAITING_CUSTOMER,
        Status.PENDING_APPROVAL,
        Status.ESCALATED,
        Status.RESOLVED,
        Status.REJECTED,
    },
    Status.AWAITING_CUSTOMER: {Status.UNDER_REVIEW, Status.ESCALATED, Status.CLOSED},
    Status.PENDING_APPROVAL: {
        Status.UNDER_REVIEW,
        Status.RESOLVED,
        Status.ESCALATED,
        Status.REJECTED,
    },
    Status.ESCALATED: {Status.UNDER_REVIEW, Status.RESOLVED, Status.REJECTED},
    Status.RESOLVED: {Status.CLOSED, Status.REOPENED},
    Status.CLOSED: {Status.REOPENED},
    Status.REOPENED: {Status.UNDER_REVIEW, Status.ESCALATED},
    Status.REJECTED: {Status.REOPENED, Status.CLOSED},
}

# Statuses in which no more work is expected.
TERMINAL_STATUSES = {Status.RESOLVED, Status.CLOSED, Status.REJECTED}
MAX_REOPENS = 3

# SLA targets by priority, in hours.
SLA_HOURS: dict[Priority, int] = {
    Priority.CRITICAL: 4,
    Priority.HIGH: 24,
    Priority.MEDIUM: 72,
    Priority.LOW: 120,
}

CATEGORIES = [
    "billing",
    "refund",
    "delivery",
    "product_defect",
    "warranty",
    "service_quality",
    "account",
    "other",
]


class GrievanceCreate(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=10000)
    order_reference: str | None = Field(default=None, max_length=80)


class MessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    message_type: MessageType = MessageType.PUBLIC


class AssignRequest(BaseModel):
    assignee_id: str


class StatusChange(BaseModel):
    status: Status
    reason: str | None = Field(default=None, max_length=500)


class PriorityChange(BaseModel):
    priority: Priority
    severity: Severity | None = None


class EscalateRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class ReopenRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class FeedbackCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


class ProposedResolution(BaseModel):
    """A recommendation. It is never an executed action."""

    action: str = Field(min_length=1, max_length=80, description="e.g. refund, replace, repair")
    summary: str = Field(min_length=1, max_length=2000)
    refund_amount: float | None = Field(default=None, ge=0)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)


class ResolutionDecision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)
    refund_amount: float | None = Field(
        default=None, gt=0, description="Amount set by the approver when the AI proposed a "
        "refund without one (the system holds no order values)")


class StatusHistoryItem(BaseModel):
    status: Status
    changed_by: str | None = None
    changed_at: datetime
    reason: str | None = None


class GrievanceOut(BaseModel):
    id: str
    ticket_id: str
    customer_id: str
    assigned_to: str | None = None
    category: str
    subject: str
    description: str
    status: Status
    priority: Priority
    severity: Severity | None = None
    order_reference: str | None = None
    status_history: list[StatusHistoryItem]
    proposed_resolution: dict[str, Any] | None = None
    actual_resolution: dict[str, Any] | None = None
    reopen_count: int = 0
    sla_due_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    id: str
    sender_id: str | None
    sender_role: str
    message_type: MessageType
    body: str
    created_at: datetime


class AttachmentOut(BaseModel):
    id: str
    filename: str
    content_type: str
    size_bytes: int
    created_at: datetime


def _s(value: Any) -> str | None:
    return str(value) if value is not None else None


def _jsonable(value: Any) -> Any:
    """Recursively convert ObjectIds to strings so nested dicts serialise."""
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, ObjectId):
        return str(value)
    return value


def grievance_to_out(doc: dict[str, Any], *, for_customer: bool = False) -> GrievanceOut:
    """Serialise a grievance. Customers never see the agent's unapproved proposal."""
    history = [
        StatusHistoryItem(
            status=h["status"],
            changed_by=_s(h.get("changed_by")),
            changed_at=h["changed_at"],
            reason=None if for_customer else h.get("reason"),
        )
        for h in doc.get("status_history", [])
    ]
    return GrievanceOut(
        id=str(doc["_id"]),
        ticket_id=doc["ticket_id"],
        customer_id=str(doc["customer_id"]),
        assigned_to=_s(doc.get("assigned_to")),
        category=doc["category"],
        subject=doc["subject"],
        description=doc["description"],
        status=doc["status"],
        priority=doc["priority"],
        severity=None if for_customer else doc.get("severity"),
        order_reference=doc.get("order_reference"),
        status_history=history,
        proposed_resolution=None if for_customer else _jsonable(doc.get("proposed_resolution")),
        actual_resolution=_jsonable(doc.get("actual_resolution")),
        reopen_count=doc.get("reopen_count", 0),
        sla_due_at=doc.get("sla_due_at"),
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
    )


def message_to_out(doc: dict[str, Any]) -> MessageOut:
    return MessageOut(
        id=str(doc["_id"]),
        sender_id=_s(doc.get("sender_id")),
        sender_role=doc["sender_role"],
        message_type=doc["message_type"],
        body=doc["body"],
        created_at=doc["created_at"],
    )


def attachment_to_out(doc: dict[str, Any]) -> AttachmentOut:
    return AttachmentOut(
        id=str(doc["_id"]),
        filename=doc["filename"],
        content_type=doc["content_type"],
        size_bytes=doc["size_bytes"],
        created_at=doc["created_at"],
    )
