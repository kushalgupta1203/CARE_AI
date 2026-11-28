"""Retrieval over FAISS + MongoDB with metadata filtering, citations and a
no-answer fallback."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pymongo.database import Database

from backend.core.config import Settings, get_settings
from backend.rag.embeddings import Embedder, get_embedder
from backend.rag.vector_store import get_store


@dataclass
class Citation:
    chunk_id: str
    document_id: str
    title: str
    doc_type: str
    version: int
    page: int | None
    score: float
    text: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "title": self.title,
            "doc_type": self.doc_type,
            "version": self.version,
            "page": self.page,
            "score": round(self.score, 4),
            "text": self.text,
        }


@dataclass
class RetrievalResult:
    query: str
    citations: list[Citation] = field(default_factory=list)
    top_score: float = 0.0
    # 0..1 relevance of the best evidence. 0 when nothing met the threshold.
    confidence: float = 0.0
    sufficient: bool = False
    reason: str = ""

    def context_text(self) -> str:
        """Numbered, source-labelled context for prompting."""
        return "\n\n".join(
            f"[{i}] ({c.title} v{c.version}{f', p.{c.page}' if c.page else ''})\n{c.text}"
            for i, c in enumerate(self.citations, start=1)
        )


def retrieve(
    db: Database,
    query: str,
    *,
    role: str | None = None,
    doc_types: list[str] | None = None,
    top_k: int | None = None,
    min_score: float | None = None,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> RetrievalResult:
    """Find policy chunks relevant to ``query``.

    ``role`` applies document-level access control (``None`` means a trusted internal
    caller such as the agent workflow). Returns ``sufficient=False`` when nothing meets
    ``min_score`` so callers can refuse to answer instead of guessing.
    """
    settings = settings or get_settings()
    top_k = top_k or settings.rag_top_k
    threshold = settings.rag_min_score if min_score is None else min_score
    query = (query or "").strip()
    if not query:
        return RetrievalResult(query=query, reason="empty query")

    embedder = embedder or get_embedder()
    store = get_store(embedder.dim, settings)
    if store.count == 0:
        return RetrievalResult(query=query, reason="knowledge base is empty")

    vector = embedder.embed([query])[0]
    mongo_filter: dict[str, Any] = {}
    if role:
        mongo_filter["metadata.allowed_roles"] = role
    if doc_types:
        mongo_filter["metadata.doc_type"] = {"$in": doc_types}

    # Filters are applied after the vector search, so widen the search until enough
    # chunks survive or the whole index has been examined.
    fetch = max(top_k * 5, 20)
    kept: list[tuple[dict[str, Any], float]] = []
    while True:
        hits = store.search(vector, fetch)
        scores = dict(hits)
        docs = {
            c["faiss_id"]: c
            for c in db.knowledge_chunks.find({"faiss_id": {"$in": list(scores)}, **mongo_filter})
        }
        kept = [(docs[i], s) for i, s in hits if i in docs and s >= threshold]
        if len(kept) >= top_k or fetch >= store.count or len(hits) < fetch:
            break
        fetch *= 3

    kept = kept[:top_k]
    if not kept:
        best = max((s for _, s in hits), default=0.0)
        return RetrievalResult(
            query=query, top_score=best, reason="no sufficiently relevant policy found"
        )

    citations = [
        Citation(
            chunk_id=str(c["_id"]),
            document_id=str(c["document_id"]),
            title=(c.get("metadata") or {}).get("title", ""),
            doc_type=(c.get("metadata") or {}).get("doc_type", ""),
            version=c["document_version"],
            page=c.get("page"),
            score=s,
            text=c["text"],
        )
        for c, s in kept
    ]
    top = citations[0].score
    return RetrievalResult(
        query=query,
        citations=citations,
        top_score=top,
        confidence=max(0.0, min(1.0, top)),
        sufficient=True,
        reason="ok",
    )
