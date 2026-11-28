"""Knowledge document endpoints (admin-managed, role-filtered reads)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status

from backend.core.config import get_settings
from backend.core.dependencies import CurrentUser, DbDep, require_role
from backend.models.document import (
    DocType,
    DocumentOut,
    SearchRequest,
    SearchResponse,
    document_to_out,
)
from backend.models.user import Role
from backend.rag.retrieval import retrieve
from backend.services import document_service as svc

router = APIRouter(prefix="/documents", tags=["documents"])
Admin = Annotated[dict, Depends(require_role(Role.ADMIN))]


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def upload(
    admin: Admin,
    db: DbDep,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=200)],
    doc_type: Annotated[DocType, Form()],
    allowed_roles: Annotated[str | None, Form(description="Comma-separated roles")] = None,
) -> DocumentOut:
    """Upload a policy/manual/FAQ. Re-using a title creates a new version."""
    settings = get_settings()
    content = file.file.read(settings.max_file_size_mb * 1024 * 1024 + 1)
    roles = [r.strip() for r in allowed_roles.split(",") if r.strip()] if allowed_roles else None
    doc = svc.upload_document(
        db, admin, file.filename or "", content, title, doc_type, roles, settings
    )
    return document_to_out(doc)


@router.get("", response_model=list[DocumentOut])
def list_documents(
    user: CurrentUser, db: DbDep, doc_type: str | None = None, status_: str | None = None
) -> list[DocumentOut]:
    return [document_to_out(d) for d in svc.list_documents(db, user, doc_type, status_)]


@router.post("/search", response_model=SearchResponse)
def search(body: SearchRequest, user: CurrentUser, db: DbDep) -> SearchResponse:
    """Semantic search limited to documents the caller's role may read."""
    result = retrieve(
        db, body.query, role=user["role"], top_k=body.top_k,
        doc_types=[d.value for d in body.doc_types] if body.doc_types else None,
    )
    return SearchResponse(
        sufficient=result.sufficient,
        confidence=round(result.confidence, 4),
        reason=result.reason,
        citations=[c.as_dict() for c in result.citations],
    )


@router.post("/rebuild-index")
def rebuild(admin: Admin, db: DbDep) -> dict[str, int]:
    return {"vectors": svc.rebuild_index(db, admin)}


@router.get("/{document_id}", response_model=DocumentOut)
def get_one(document_id: str, user: CurrentUser, db: DbDep) -> DocumentOut:
    return document_to_out(svc.get_document(db, user, document_id))


@router.post("/{document_id}/reindex", response_model=DocumentOut)
def reindex(document_id: str, admin: Admin, db: DbDep) -> DocumentOut:
    return document_to_out(svc.reindex_document(db, admin, document_id))


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(document_id: str, admin: Admin, db: DbDep) -> Response:
    svc.delete_document(db, admin, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
