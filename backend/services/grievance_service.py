"""Grievance lifecycle business logic (Module B)."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import string
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from backend.core.config import Settings, get_settings
from backend.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationFailure,
)
from backend.models.grievance import (
    MAX_REOPENS,
    SLA_HOURS,
    TERMINAL_STATUSES,
    TRANSITIONS,
    FeedbackCreate,
    GrievanceCreate,
    MessageCreate,
    MessageType,
    Priority,
    PriorityChange,
    ProposedResolution,
    Status,
)
from backend.models.user import Role
from backend.services.audit_service import log_event

_TICKET_CHARS = string.ascii_uppercase + string.digits
STAFF_ROLES = {Role.SUPPORT_AGENT.value, Role.ADMIN.value}

ALLOWED_UPLOADS: dict[str, tuple[str, ...]] = {
    ".png": ("image/png",),
    ".jpg": ("image/jpeg",),
    ".jpeg": ("image/jpeg",),
    ".pdf": ("application/pdf",),
    ".txt": ("text/plain",),
}
_MAGIC: dict[str, bytes] = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff",
                            ".jpeg": b"\xff\xd8\xff", ".pdf": b"%PDF-"}


def _now() -> datetime:
    return datetime.now(UTC)


def _oid(value: str, what: str = "Grievance") -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError) as exc:
        raise NotFoundError(f"{what} not found") from exc


def is_staff(user: dict[str, Any]) -> bool:
    return user["role"] in STAFF_ROLES


def _audit(db: Database, action: str, actor: dict[str, Any] | None, g: dict[str, Any], **details: Any) -> None:
    log_event(
        db,
        action,
        "success",
        actor_id=actor["_id"] if actor else None,
        actor_role=actor["role"] if actor else "system",
        resource_type="grievance",
        resource_id=g["ticket_id"],
        details=details or None,
    )


def generate_ticket_id(now: datetime | None = None) -> str:
    """``CARE-YYYYMMDD-XXXXXX`` with a random 6-character suffix."""
    stamp = (now or _now()).strftime("%Y%m%d")
    return f"CARE-{stamp}-{''.join(secrets.choice(_TICKET_CHARS) for _ in range(6))}"


def sla_due(created_at: datetime, priority: Priority | str) -> datetime:
    return created_at + timedelta(hours=SLA_HOURS[Priority(priority)])


# ---- Access ----------------------------------------------------------------------
def get_grievance(db: Database, user: dict[str, Any], grievance_id: str) -> dict[str, Any]:
    """Fetch a grievance if the user may see it. Customers get 404 for others' tickets."""
    g = db.grievances.find_one({"_id": _oid(grievance_id)})
    if g is None or (not is_staff(user) and g["customer_id"] != user["_id"]):
        raise NotFoundError("Grievance not found")
    return g


def get_by_ticket(db: Database, user: dict[str, Any], ticket_id: str) -> dict[str, Any]:
    g = db.grievances.find_one({"ticket_id": ticket_id.upper()})
    if g is None or (not is_staff(user) and g["customer_id"] != user["_id"]):
        raise NotFoundError("Grievance not found")
    return g


# ---- Create / list -----------------------------------------------------------------
def create_grievance(
    db: Database, customer: dict[str, Any], data: GrievanceCreate
) -> dict[str, Any]:
    now = _now()
    doc: dict[str, Any] = {
        "customer_id": customer["_id"],
        "assigned_to": None,
        "category": data.category.strip().lower(),
        "subject": data.subject.strip(),
        "description": data.description.strip(),
        "status": Status.SUBMITTED.value,
        "priority": Priority.MEDIUM.value,
        "severity": None,
        "order_reference": data.order_reference,
        "status_history": [
            {"status": Status.SUBMITTED.value, "changed_by": customer["_id"], "changed_at": now,
             "reason": "Grievance submitted"}
        ],
        "proposed_resolution": None,
        "actual_resolution": None,
        "reopen_count": 0,
        "sla_due_at": sla_due(now, Priority.MEDIUM),
        "created_at": now,
        "updated_at": now,
    }
    for _ in range(5):  # retry on the (unlikely) ticket-ID collision
        doc["ticket_id"] = generate_ticket_id(now)
        try:
            doc["_id"] = db.grievances.insert_one(doc).inserted_id
            break
        except DuplicateKeyError:
            continue
    else:  # pragma: no cover
        raise ConflictError("Could not allocate a ticket ID, please retry")
    _audit(db, "grievance.create", customer, doc, category=doc["category"])
    return doc


def list_grievances(
    db: Database,
    user: dict[str, Any],
    *,
    status: str | None = None,
    priority: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    assigned_to: str | None = None,
    skip: int = 0,
    limit: int = 50,
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {}
    if not is_staff(user):
        query["customer_id"] = user["_id"]
    for key, value in (("status", status), ("priority", priority), ("severity", severity),
                       ("category", category)):
        if value:
            query[key] = value
    if assigned_to and is_staff(user):
        query["assigned_to"] = _oid(assigned_to, "User")
    limit = max(1, min(limit, 200))
    cursor = db.grievances.find(query).sort("created_at", -1).skip(max(skip, 0)).limit(limit)
    return list(cursor)


def customer_history(db: Database, customer_id: ObjectId, limit: int = 20) -> list[dict[str, Any]]:
    """Recent grievances of a customer (used by staff and the investigation agent)."""
    return list(db.grievances.find({"customer_id": customer_id}).sort("created_at", -1).limit(limit))


# ---- State transitions ----------------------------------------------------------------
def _transition(
    db: Database,
    g: dict[str, Any],
    new_status: Status,
    actor: dict[str, Any] | None,
    reason: str | None,
    extra: dict[str, Any] | None = None,
    *,
    validate: bool = True,
) -> dict[str, Any]:
    """Atomically move a grievance to ``new_status``. The filter on the current status
    makes concurrent or repeated requests fail instead of double-applying."""
    current = Status(g["status"])
    if validate and new_status not in TRANSITIONS.get(current, set()):
        raise ValidationFailure(f"Cannot move from '{current.value}' to '{new_status.value}'")
    now = _now()
    sets: dict[str, Any] = {"status": new_status.value, "updated_at": now, **(extra or {})}
    if new_status == Status.RESOLVED:
        sets["resolved_at"] = now
    if new_status == Status.CLOSED:
        sets["closed_at"] = now
    updated = db.grievances.find_one_and_update(
        {"_id": g["_id"], "status": current.value},
        {
            "$set": sets,
            "$push": {
                "status_history": {
                    "status": new_status.value,
                    "changed_by": actor["_id"] if actor else None,
                    "changed_at": now,
                    "reason": reason,
                }
            },
        },
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise ConflictError("Grievance was modified concurrently, please reload and retry")
    _audit(db, "grievance.status_change", actor, g, **{"from": current.value, "to": new_status.value})
    return updated


def change_status(
    db: Database, staff: dict[str, Any], g: dict[str, Any], status: Status, reason: str | None
) -> dict[str, Any]:
    if status == Status.RESOLVED:
        raise ValidationFailure(
            "Use the resolution endpoints to resolve a grievance (records the outcome)"
        )
    if status == Status.REOPENED:
        raise ValidationFailure("Only the customer can reopen a grievance")
    return _transition(db, g, status, staff, reason)


def assign(
    db: Database, admin: dict[str, Any], g: dict[str, Any], assignee_id: str
) -> dict[str, Any]:
    assignee = db.users.find_one({"_id": _oid(assignee_id, "User")})
    if not assignee or not assignee["is_active"] or assignee["role"] != Role.SUPPORT_AGENT.value:
        raise ValidationFailure("Assignee must be an active support agent")
    updated = db.grievances.find_one_and_update(
        {"_id": g["_id"]},
        {"$set": {"assigned_to": assignee["_id"], "updated_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    _audit(db, "grievance.assign", admin, g, assignee=str(assignee["_id"]))
    if updated["status"] == Status.SUBMITTED.value:
        updated = _transition(db, updated, Status.UNDER_REVIEW, admin, "Assigned to support agent")
    return updated


def change_priority(
    db: Database, staff: dict[str, Any], g: dict[str, Any], change: PriorityChange
) -> dict[str, Any]:
    sets: dict[str, Any] = {
        "priority": change.priority.value,
        "sla_due_at": sla_due(g["created_at"], change.priority),
        "updated_at": _now(),
    }
    if change.severity is not None:
        sets["severity"] = change.severity.value
    updated = db.grievances.find_one_and_update(
        {"_id": g["_id"]}, {"$set": sets}, return_document=ReturnDocument.AFTER
    )
    _audit(db, "grievance.priority_change", staff, g, priority=change.priority.value)
    return updated


def escalate(db: Database, actor: dict[str, Any] | None, g: dict[str, Any], reason: str) -> dict[str, Any]:
    return _transition(db, g, Status.ESCALATED, actor, reason)


def reopen(db: Database, customer: dict[str, Any], g: dict[str, Any], reason: str) -> dict[str, Any]:
    if g["customer_id"] != customer["_id"]:
        raise NotFoundError("Grievance not found")
    if g["status"] not in {Status.RESOLVED.value, Status.CLOSED.value, Status.REJECTED.value}:
        raise ValidationFailure("Only resolved, closed or rejected grievances can be reopened")
    if g.get("reopen_count", 0) >= MAX_REOPENS:
        raise ValidationFailure(f"A grievance can be reopened at most {MAX_REOPENS} times")
    return _transition(
        db, g, Status.REOPENED, customer, reason, {"reopen_count": g.get("reopen_count", 0) + 1}
    )


# ---- Messages / notes -------------------------------------------------------------------
def add_message(
    db: Database, user: dict[str, Any], g: dict[str, Any], data: MessageCreate
) -> dict[str, Any]:
    staff = is_staff(user)
    if not staff:
        if g["customer_id"] != user["_id"]:
            raise NotFoundError("Grievance not found")
        if data.message_type == MessageType.INTERNAL_NOTE:
            raise AuthorizationError("Customers cannot create internal notes")
        if Status(g["status"]) in TERMINAL_STATUSES:
            raise ValidationFailure("This grievance is closed. Reopen it to add messages")
    doc = {
        "grievance_id": g["_id"],
        "sender_id": user["_id"],
        "sender_role": user["role"],
        "message_type": data.message_type.value,
        "body": data.body.strip(),
        "attachment_ids": [],
        "created_at": _now(),
    }
    doc["_id"] = db.grievance_messages.insert_one(doc).inserted_id
    _audit(db, "grievance.message", user, g, type=data.message_type.value)
    # A customer reply to an information request puts the case back in review.
    if not staff and g["status"] == Status.AWAITING_CUSTOMER.value:
        _transition(db, g, Status.UNDER_REVIEW, user, "Customer provided information")
    return doc


def list_messages(db: Database, user: dict[str, Any], g: dict[str, Any]) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"grievance_id": g["_id"]}
    if not is_staff(user):
        query["message_type"] = MessageType.PUBLIC.value  # internal notes never reach customers
    return list(db.grievance_messages.find(query).sort("created_at", 1))


def timeline(db: Database, user: dict[str, Any], g: dict[str, Any]) -> list[dict[str, Any]]:
    """Merged chronological view of status changes and messages."""
    staff = is_staff(user)
    events: list[dict[str, Any]] = [
        {
            "type": "status",
            "at": h["changed_at"],
            "status": h["status"],
            "reason": h.get("reason") if staff else None,
        }
        for h in g.get("status_history", [])
    ]
    for m in list_messages(db, user, g):
        events.append(
            {"type": m["message_type"], "at": m["created_at"], "sender_role": m["sender_role"],
             "body": m["body"]}
        )
    return sorted(events, key=lambda e: e["at"])


# ---- Resolution (proposal vs. actual) -------------------------------------------------------
def propose_resolution(
    db: Database, actor: dict[str, Any] | None, g: dict[str, Any], proposal: ProposedResolution
) -> dict[str, Any]:
    """Store a *recommendation* and queue it for approval. Nothing is executed."""
    if g["status"] in {Status.RESOLVED.value, Status.CLOSED.value}:
        raise ValidationFailure("Grievance is already resolved")
    extra = {"proposed_resolution": {**proposal.model_dump(), "proposed_at": _now(),
                                     "proposed_by": actor["_id"] if actor else None}}
    current = Status(g["status"])
    if current == Status.PENDING_APPROVAL:
        updated = db.grievances.find_one_and_update(
            {"_id": g["_id"]}, {"$set": {**extra, "updated_at": _now()}},
            return_document=ReturnDocument.AFTER,
        )
        _audit(db, "grievance.resolution_proposed", actor, g)
        return updated
    # Move through under_review if needed so the state machine stays valid.
    if Status.PENDING_APPROVAL not in TRANSITIONS.get(current, set()):
        g = _transition(db, g, Status.UNDER_REVIEW, actor, "Resolution proposed", validate=False)
    updated = _transition(db, g, Status.PENDING_APPROVAL, actor, "Resolution awaiting approval", extra)
    _audit(db, "grievance.resolution_proposed", actor, g)
    return updated


def _check_refund_limit(approver: dict[str, Any], amount: float | None, settings: Settings) -> None:
    if amount and amount > settings.refund_auto_limit and approver["role"] != Role.ADMIN.value:
        raise AuthorizationError(
            f"Refunds above {settings.refund_auto_limit:g} require admin approval"
        )


def decide_resolution(
    db: Database,
    approver: dict[str, Any],
    g: dict[str, Any],
    approve: bool,
    comment: str | None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Human approval of a proposed resolution. Only staff reach this (route-guarded)."""
    settings = settings or get_settings()
    proposal = g.get("proposed_resolution")
    if g["status"] != Status.PENDING_APPROVAL.value or not proposal:
        raise ValidationFailure("No resolution is awaiting approval")
    decided_at = _now()
    record = {**proposal, "decision": "approved" if approve else "rejected",
              "decided_by": approver["_id"], "decided_at": decided_at, "comment": comment}
    if not approve:
        db.grievances.update_one({"_id": g["_id"]}, {"$push": {"resolution_history": record}})
        return _transition(
            db, g, Status.UNDER_REVIEW, approver, comment or "Proposed resolution rejected",
            {"proposed_resolution": None},
        )
    _check_refund_limit(approver, proposal.get("refund_amount"), settings)
    actual = {**proposal, "approved_by": approver["_id"], "approved_at": decided_at,
              "comment": comment}
    db.grievances.update_one({"_id": g["_id"]}, {"$push": {"resolution_history": record}})
    return _transition(
        db, g, Status.RESOLVED, approver, comment or "Resolution approved",
        {"actual_resolution": actual, "proposed_resolution": None},
    )


def resolve_manually(
    db: Database, staff: dict[str, Any], g: dict[str, Any], resolution: ProposedResolution,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Staff records a resolution they decided themselves."""
    settings = settings or get_settings()
    _check_refund_limit(staff, resolution.refund_amount, settings)
    now = _now()
    actual = {**resolution.model_dump(), "approved_by": staff["_id"], "approved_at": now,
              "manual": True}
    if Status(g["status"]) in TERMINAL_STATUSES:
        raise ValidationFailure("Grievance is already in a final state")
    if Status.RESOLVED not in TRANSITIONS.get(Status(g["status"]), set()):
        g = _transition(db, g, Status.UNDER_REVIEW, staff, "Manual resolution", validate=False)
    return _transition(db, g, Status.RESOLVED, staff, "Resolved by staff", {"actual_resolution": actual})


# ---- Feedback ---------------------------------------------------------------------------------
def submit_feedback(
    db: Database, customer: dict[str, Any], g: dict[str, Any], data: FeedbackCreate
) -> dict[str, Any]:
    if g["customer_id"] != customer["_id"]:
        raise NotFoundError("Grievance not found")
    if g["status"] not in {Status.RESOLVED.value, Status.CLOSED.value}:
        raise ValidationFailure("Feedback can be given once the grievance is resolved")
    doc = {"grievance_id": g["_id"], "customer_id": customer["_id"], "rating": data.rating,
           "comment": data.comment, "created_at": _now()}
    try:
        doc["_id"] = db.feedback.insert_one(doc).inserted_id
    except DuplicateKeyError as exc:
        raise ConflictError("Feedback has already been submitted") from exc
    _audit(db, "grievance.feedback", customer, g, rating=data.rating)
    return doc


# ---- Attachments --------------------------------------------------------------------------------
def _safe_filename(name: str) -> str:
    base = os.path.basename(name.replace("\\", "/")).strip()
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base)[:120]
    if not base or base.startswith("."):
        raise ValidationFailure("Invalid filename")
    return base


def validate_upload(filename: str, content: bytes, settings: Settings) -> tuple[str, str, str]:
    """Check extension, size and content signature. Returns (safe_name, ext, content_type)."""
    safe = _safe_filename(filename)
    ext = Path(safe).suffix.lower()
    if ext not in ALLOWED_UPLOADS:
        raise ValidationFailure(f"File type not allowed. Allowed: {', '.join(sorted(ALLOWED_UPLOADS))}")
    if not content:
        raise ValidationFailure("File is empty")
    if len(content) > settings.max_file_size_mb * 1024 * 1024:
        raise ValidationFailure(f"File exceeds {settings.max_file_size_mb} MB limit")
    magic = _MAGIC.get(ext)
    if magic and not content.startswith(magic):
        raise ValidationFailure("File content does not match its extension")
    if ext == ".txt":
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValidationFailure("Text file must be UTF-8") from exc
    return safe, ext, ALLOWED_UPLOADS[ext][0]


def add_attachment(
    db: Database, user: dict[str, Any], g: dict[str, Any], filename: str, content: bytes,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    if not is_staff(user) and g["customer_id"] != user["_id"]:
        raise NotFoundError("Grievance not found")
    safe, ext, content_type = validate_upload(filename, content, settings)
    folder = settings.attachments_dir / str(g["_id"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}{ext}"
    path.write_bytes(content)
    doc = {
        "grievance_id": g["_id"], "uploaded_by": user["_id"], "filename": safe,
        "content_type": content_type, "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(), "storage_path": str(path),
        "created_at": _now(),
    }
    doc["_id"] = db.grievance_attachments.insert_one(doc).inserted_id
    _audit(db, "grievance.attachment_add", user, g, filename=safe)
    return doc


def list_attachments(db: Database, g: dict[str, Any]) -> list[dict[str, Any]]:
    return list(db.grievance_attachments.find({"grievance_id": g["_id"]}).sort("created_at", 1))


def get_attachment(db: Database, g: dict[str, Any], attachment_id: str) -> dict[str, Any]:
    doc = db.grievance_attachments.find_one(
        {"_id": _oid(attachment_id, "Attachment"), "grievance_id": g["_id"]}
    )
    if doc is None or not Path(doc["storage_path"]).is_file():
        raise NotFoundError("Attachment not found")
    return doc


# ---- System (AI workflow) helpers ---------------------------------------------------------------
def system_transition(
    db: Database, g: dict[str, Any], status: Status, reason: str | None,
    extra: dict[str, Any] | None = None, *, validate: bool = True,
) -> dict[str, Any]:
    """Status change made by the automated workflow (no human actor)."""
    return _transition(db, g, status, None, reason, extra, validate=validate)


def add_system_message(db: Database, g: dict[str, Any], body: str) -> dict[str, Any]:
    """Public message authored by the AI assistant (visible to the customer)."""
    doc = {
        "grievance_id": g["_id"], "sender_id": None, "sender_role": "ai_agent",
        "message_type": MessageType.PUBLIC.value, "body": body.strip(), "attachment_ids": [],
        "created_at": _now(),
    }
    doc["_id"] = db.grievance_messages.insert_one(doc).inserted_id
    _audit(db, "grievance.ai_message", None, g)
    return doc


def set_workflow_active(db: Database, grievance_id: ObjectId, active: bool) -> None:
    """Marks that an AI workflow owns the pending resolution (blocks the manual decision
    endpoint so the graph cannot be bypassed)."""
    db.grievances.update_one(
        {"_id": grievance_id}, {"$set": {"agent_workflow_active": active, "updated_at": _now()}}
    )
