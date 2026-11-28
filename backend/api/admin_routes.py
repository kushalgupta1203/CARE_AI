"""Admin and monitoring endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from backend.core.dependencies import DbDep, require_role
from backend.models.user import Role
from backend.observability import metrics
from backend.services import analytics_service

router = APIRouter(prefix="/admin", tags=["admin"])
Staff = Annotated[dict, Depends(require_role(Role.SUPPORT_AGENT, Role.ADMIN))]
Admin = Annotated[dict, Depends(require_role(Role.ADMIN))]


@router.get("/analytics")
def analytics(_staff: Staff, db: DbDep) -> dict[str, Any]:
    """Ticket, SLA, feedback and AI-workflow aggregates for the dashboard."""
    return analytics_service.summary(db)


@router.get("/agent-performance")
def agent_performance(_admin: Admin, db: DbDep) -> list[dict[str, Any]]:
    return analytics_service.agent_performance(db)


@router.get("/audit-logs")
def audit_logs(
    _admin: Admin,
    db: DbDep,
    resource_id: str | None = None,
    actor_id: str | None = None,
    action: str | None = None,
    outcome: str | None = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict[str, Any]]:
    """Search the audit trail, e.g. ``resource_id=<ticket id>`` for one grievance."""
    return analytics_service.audit_logs(
        db, resource_id=resource_id, actor_id=actor_id, action=action, outcome=outcome,
        skip=skip, limit=limit,
    )


@router.get("/metrics")
def prometheus_metrics(_admin: Admin) -> Response:
    """Prometheus exposition. Admin-only because it reveals internal activity."""
    return Response(metrics.render(), media_type="text/plain; version=0.0.4")
