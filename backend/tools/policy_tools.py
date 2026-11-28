"""Policy search tool (RAG). Agents are trusted internal callers, so no role filter."""

from __future__ import annotations

from typing import Any

from pymongo.database import Database

from backend.core.config import Settings
from backend.rag.retrieval import retrieve


def search_policies(
    db: Database, query: str, settings: Settings, doc_types: list[str] | None = None
) -> dict[str, Any]:
    result = retrieve(db, query, role=None, doc_types=doc_types, settings=settings)
    return {
        "sufficient": result.sufficient,
        "confidence": result.confidence,
        "reason": result.reason,
        "citations": [c.as_dict() for c in result.citations],
        "context": result.context_text(),
    }
