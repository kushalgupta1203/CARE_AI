"""Pydantic models for knowledge documents and retrieval."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class DocType(StrEnum):
    WARRANTY_POLICY = "warranty_policy"
    REFUND_POLICY = "refund_policy"
    REPLACEMENT_POLICY = "replacement_policy"
    SERVICE_SOP = "service_sop"
    PRODUCT_MANUAL = "product_manual"
    FAQ = "faq"
    ESCALATION_POLICY = "escalation_policy"
    SLA = "sla"
    OTHER = "other"


class DocumentOut(BaseModel):
    id: str
    title: str
    doc_type: DocType
    version: int
    status: str
    filename: str
    size_bytes: int
    chunk_count: int
    allowed_roles: list[str]
    uploaded_by: str
    created_at: datetime
    updated_at: datetime


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(default=4, ge=1, le=10)
    doc_types: list[DocType] | None = None


class SearchResponse(BaseModel):
    sufficient: bool
    confidence: float
    reason: str
    citations: list[dict[str, Any]]


def document_to_out(doc: dict[str, Any]) -> DocumentOut:
    return DocumentOut(
        id=str(doc["_id"]),
        title=doc["title"],
        doc_type=doc["doc_type"],
        version=doc["version"],
        status=doc["status"],
        filename=doc["filename"],
        size_bytes=doc.get("size_bytes", 0),
        chunk_count=doc.get("chunk_count", 0),
        allowed_roles=doc.get("allowed_roles", []),
        uploaded_by=str(doc["uploaded_by"]),
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
    )
