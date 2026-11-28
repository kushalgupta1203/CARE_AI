"""Grievance endpoints. Tickets are addressed by their human-readable ticket ID."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, UploadFile, status
from fastapi.responses import FileResponse

from backend.core.config import get_settings
from backend.core.dependencies import CurrentUser, DbDep, require_role
from backend.core.exceptions import ValidationFailure
from backend.models.grievance import (
    AssignRequest,
    AttachmentOut,
    EscalateRequest,
    FeedbackCreate,
    GrievanceCreate,
    GrievanceOut,
    MessageCreate,
    MessageOut,
    PriorityChange,
    ProposedResolution,
    ReopenRequest,
    ResolutionDecision,
    StatusChange,
    attachment_to_out,
    grievance_to_out,
    message_to_out,
)
from backend.models.user import Role
from backend.observability.logging import get_logger
from backend.services import agent_service
from backend.services import grievance_service as svc

logger = get_logger(__name__)
router = APIRouter(prefix="/grievances", tags=["grievances"])
customers_router = APIRouter(prefix="/customers", tags=["grievances"])

Staff = Annotated[dict, Depends(require_role(Role.SUPPORT_AGENT, Role.ADMIN))]
Admin = Annotated[dict, Depends(require_role(Role.ADMIN))]
Customer = Annotated[dict, Depends(require_role(Role.CUSTOMER))]


def _out(user: dict[str, Any], doc: dict[str, Any]) -> GrievanceOut:
    return grievance_to_out(doc, for_customer=not svc.is_staff(user))


@router.post("", response_model=GrievanceOut, status_code=status.HTTP_201_CREATED)
def submit(
    body: GrievanceCreate, user: Customer, db: DbDep, background: BackgroundTasks
) -> GrievanceOut:
    grievance = svc.create_grievance(db, user, body)
    if get_settings().auto_run_workflow:
        try:
            execution, created = agent_service.start_workflow(db, grievance, None)
            if created:
                background.add_task(agent_service.run_workflow, db, execution["_id"])
        except Exception as exc:  # noqa: BLE001 - the ticket is saved; staff can run the AI later
            logger.error("auto_workflow_start_failed", error=type(exc).__name__)
    return _out(user, grievance)


@router.get("", response_model=list[GrievanceOut])
def list_grievances(
    user: CurrentUser,
    db: DbDep,
    status_: Annotated[str | None, Query(alias="status")] = None,
    priority: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    assigned_to: str | None = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[GrievanceOut]:
    docs = svc.list_grievances(
        db, user, status=status_, priority=priority, severity=severity, category=category,
        assigned_to=assigned_to, skip=skip, limit=limit,
    )
    return [_out(user, d) for d in docs]


@router.get("/{ticket_id}", response_model=GrievanceOut)
def get_one(ticket_id: str, user: CurrentUser, db: DbDep) -> GrievanceOut:
    return _out(user, svc.get_by_ticket(db, user, ticket_id))


@router.get("/{ticket_id}/timeline")
def get_timeline(ticket_id: str, user: CurrentUser, db: DbDep) -> list[dict[str, Any]]:
    return svc.timeline(db, user, svc.get_by_ticket(db, user, ticket_id))


# ---- Messages ------------------------------------------------------------------------
@router.get("/{ticket_id}/messages", response_model=list[MessageOut])
def get_messages(ticket_id: str, user: CurrentUser, db: DbDep) -> list[MessageOut]:
    g = svc.get_by_ticket(db, user, ticket_id)
    return [message_to_out(m) for m in svc.list_messages(db, user, g)]


@router.post("/{ticket_id}/messages", response_model=MessageOut, status_code=201)
def post_message(ticket_id: str, body: MessageCreate, user: CurrentUser, db: DbDep) -> MessageOut:
    g = svc.get_by_ticket(db, user, ticket_id)
    return message_to_out(svc.add_message(db, user, g, body))


# ---- Attachments -----------------------------------------------------------------------
@router.post("/{ticket_id}/attachments", response_model=AttachmentOut, status_code=201)
def upload_attachment(
    ticket_id: str, user: CurrentUser, db: DbDep, file: Annotated[UploadFile, File()]
) -> AttachmentOut:
    settings = get_settings()
    g = svc.get_by_ticket(db, user, ticket_id)
    limit = settings.max_file_size_mb * 1024 * 1024
    content = file.file.read(limit + 1)  # bounded read; oversize is rejected by the service
    return attachment_to_out(svc.add_attachment(db, user, g, file.filename or "", content, settings))


@router.get("/{ticket_id}/attachments", response_model=list[AttachmentOut])
def get_attachments(ticket_id: str, user: CurrentUser, db: DbDep) -> list[AttachmentOut]:
    g = svc.get_by_ticket(db, user, ticket_id)
    return [attachment_to_out(a) for a in svc.list_attachments(db, g)]


@router.get("/{ticket_id}/attachments/{attachment_id}")
def download_attachment(
    ticket_id: str, attachment_id: str, user: CurrentUser, db: DbDep
) -> FileResponse:
    g = svc.get_by_ticket(db, user, ticket_id)
    doc = svc.get_attachment(db, g, attachment_id)
    return FileResponse(
        doc["storage_path"],
        media_type=doc["content_type"],
        filename=doc["filename"],
        headers={"X-Content-Type-Options": "nosniff"},
    )


# ---- Staff actions -----------------------------------------------------------------------
@router.post("/{ticket_id}/assign", response_model=GrievanceOut)
def assign(ticket_id: str, body: AssignRequest, admin: Admin, db: DbDep) -> GrievanceOut:
    g = svc.get_by_ticket(db, admin, ticket_id)
    return _out(admin, svc.assign(db, admin, g, body.assignee_id))


@router.patch("/{ticket_id}/status", response_model=GrievanceOut)
def change_status(ticket_id: str, body: StatusChange, staff: Staff, db: DbDep) -> GrievanceOut:
    g = svc.get_by_ticket(db, staff, ticket_id)
    return _out(staff, svc.change_status(db, staff, g, body.status, body.reason))


@router.patch("/{ticket_id}/priority", response_model=GrievanceOut)
def change_priority(ticket_id: str, body: PriorityChange, staff: Staff, db: DbDep) -> GrievanceOut:
    g = svc.get_by_ticket(db, staff, ticket_id)
    return _out(staff, svc.change_priority(db, staff, g, body))


@router.post("/{ticket_id}/escalate", response_model=GrievanceOut)
def escalate(ticket_id: str, body: EscalateRequest, staff: Staff, db: DbDep) -> GrievanceOut:
    g = svc.get_by_ticket(db, staff, ticket_id)
    return _out(staff, svc.escalate(db, staff, g, body.reason))


@router.post("/{ticket_id}/resolution/propose", response_model=GrievanceOut)
def propose(ticket_id: str, body: ProposedResolution, staff: Staff, db: DbDep) -> GrievanceOut:
    g = svc.get_by_ticket(db, staff, ticket_id)
    return _out(staff, svc.propose_resolution(db, staff, g, body))


@router.post("/{ticket_id}/resolution/decision", response_model=GrievanceOut)
def decide(ticket_id: str, body: ResolutionDecision, staff: Staff, db: DbDep) -> GrievanceOut:
    g = svc.get_by_ticket(db, staff, ticket_id)
    if g.get("agent_workflow_active"):
        # Resolutions produced by the AI workflow are decided via /agent/... so the
        # workflow resumes. Kept here as a guard against bypassing the graph.
        raise ValidationFailure("This resolution is managed by the AI workflow approval endpoint")
    return _out(staff, svc.decide_resolution(db, staff, g, body.approve, body.comment))


@router.post("/{ticket_id}/resolution/manual", response_model=GrievanceOut)
def resolve_manually(
    ticket_id: str, body: ProposedResolution, staff: Staff, db: DbDep
) -> GrievanceOut:
    g = svc.get_by_ticket(db, staff, ticket_id)
    return _out(staff, svc.resolve_manually(db, staff, g, body))


# ---- Customer actions -----------------------------------------------------------------------
@router.post("/{ticket_id}/reopen", response_model=GrievanceOut)
def reopen(ticket_id: str, body: ReopenRequest, user: Customer, db: DbDep) -> GrievanceOut:
    g = svc.get_by_ticket(db, user, ticket_id)
    return _out(user, svc.reopen(db, user, g, body.reason))


@router.post("/{ticket_id}/feedback", status_code=201)
def feedback(ticket_id: str, body: FeedbackCreate, user: Customer, db: DbDep) -> dict[str, Any]:
    g = svc.get_by_ticket(db, user, ticket_id)
    doc = svc.submit_feedback(db, user, g, body)
    return {"id": str(doc["_id"]), "rating": doc["rating"]}


# ---- Customer history (staff) ----------------------------------------------------------------
@customers_router.get("/{customer_id}/grievances", response_model=list[GrievanceOut])
def customer_grievances(customer_id: str, staff: Staff, db: DbDep) -> list[GrievanceOut]:
    from backend.services.auth_service import get_user

    customer = get_user(db, customer_id)
    return [_out(staff, d) for d in svc.customer_history(db, customer["_id"])]
