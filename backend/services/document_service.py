"""Knowledge document management: upload, versioning, indexing, deletion (Module E)."""

from __future__ import annotations

import hashlib
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from bson import ObjectId
from bson.errors import InvalidId
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from backend.core.config import Settings, get_settings
from backend.core.exceptions import ConflictError, NotFoundError, ValidationFailure
from backend.models.document import DocType
from backend.models.user import Role
from backend.observability.logging import get_logger
from backend.rag.chunking import chunk_segments
from backend.rag.embeddings import Embedder, get_embedder
from backend.rag.ingestion import (
    SUPPORTED_EXTENSIONS,
    check_signature,
    extract_segments,
)
from backend.rag.vector_store import get_store
from backend.services.audit_service import log_event

logger = get_logger(__name__)

DEFAULT_ROLES = [Role.SUPPORT_AGENT.value, Role.ADMIN.value]
_EMBED_BATCH = 64


def _now() -> datetime:
    return datetime.now(UTC)


def _oid(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError) as exc:
        raise NotFoundError("Document not found") from exc


def _new_faiss_id() -> int:
    """Random positive 63-bit integer (fits FAISS int64 ids; uniqueness is also
    enforced by a unique index in MongoDB)."""
    return uuid.uuid4().int >> 65


def _safe_name(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name.replace("\\", "/")).name)[:120].strip()
    if not base or base.startswith("."):
        raise ValidationFailure("Invalid filename")
    return base


def _audit(db: Database, action: str, user: dict[str, Any], doc: dict[str, Any], **d: Any) -> None:
    log_event(db, action, "success", actor_id=user["_id"], actor_role=user["role"],
              resource_type="document", resource_id=str(doc["_id"]), details=d or None)


# ---- Index maintenance -----------------------------------------------------------------
def _remove_chunks(db: Database, document_id: ObjectId, embedder: Embedder, settings: Settings) -> int:
    ids = [c["faiss_id"] for c in db.knowledge_chunks.find({"document_id": document_id}, {"faiss_id": 1})]
    if ids:
        get_store(embedder.dim, settings).remove(ids)
    return db.knowledge_chunks.delete_many({"document_id": document_id}).deleted_count


def _index_document(
    db: Database, doc: dict[str, Any], settings: Settings, embedder: Embedder
) -> int:
    """Extract, chunk, embed and index a stored document. Returns the chunk count."""
    segments = extract_segments(Path(doc["storage_path"]))
    chunks = chunk_segments(segments, settings.chunk_size, settings.chunk_overlap)
    if not chunks:
        raise ValidationFailure("Document produced no indexable content")

    vectors = []
    for i in range(0, len(chunks), _EMBED_BATCH):
        vectors.append(embedder.embed([c.text for c in chunks[i : i + _EMBED_BATCH]]))
    matrix = np.vstack(vectors)

    now = _now()
    meta = {"title": doc["title"], "doc_type": doc["doc_type"], "allowed_roles": doc["allowed_roles"]}
    records = [
        {
            "document_id": doc["_id"], "document_version": doc["version"],
            "chunk_index": c.chunk_index, "text": c.text, "faiss_id": _new_faiss_id(),
            "page": c.page, "metadata": meta, "created_at": now,
        }
        for c in chunks
    ]
    db.knowledge_chunks.insert_many(records)
    try:
        get_store(embedder.dim, settings).add([r["faiss_id"] for r in records], matrix)
    except Exception:
        db.knowledge_chunks.delete_many({"document_id": doc["_id"]})
        raise
    return len(records)


# ---- Public operations -------------------------------------------------------------------------
def upload_document(
    db: Database,
    admin: dict[str, Any],
    filename: str,
    content: bytes,
    title: str,
    doc_type: DocType,
    allowed_roles: list[str] | None = None,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> dict[str, Any]:
    """Store and index a document. Re-uploading a title creates a new version and
    archives the previous one (its chunks leave the index)."""
    settings = settings or get_settings()
    embedder = embedder or get_embedder()
    safe = _safe_name(filename)
    ext = Path(safe).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValidationFailure(f"Unsupported type. Allowed: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    if not content:
        raise ValidationFailure("File is empty")
    if len(content) > settings.max_file_size_mb * 1024 * 1024:
        raise ValidationFailure(f"File exceeds {settings.max_file_size_mb} MB limit")
    check_signature(ext, content)

    roles = allowed_roles or DEFAULT_ROLES
    invalid = set(roles) - {r.value for r in Role}
    if invalid:
        raise ValidationFailure(f"Unknown roles: {', '.join(sorted(invalid))}")
    title = title.strip()
    if not title:
        raise ValidationFailure("Title is required")

    sha = hashlib.sha256(content).hexdigest()
    latest = db.knowledge_documents.find_one({"title": title}, sort=[("version", -1)])
    if latest and latest.get("sha256") == sha and latest["status"] == "active":
        raise ConflictError("This exact file is already the active version of this document")
    version = (latest["version"] + 1) if latest else 1

    now = _now()
    doc: dict[str, Any] = {
        "title": title, "doc_type": doc_type.value, "version": version, "status": "processing",
        "filename": safe, "content_type": None, "size_bytes": len(content), "sha256": sha,
        "storage_path": "", "allowed_roles": roles, "chunk_count": 0, "metadata": None,
        "uploaded_by": admin["_id"], "created_at": now, "updated_at": now,
    }
    try:
        doc["_id"] = db.knowledge_documents.insert_one(doc).inserted_id
    except DuplicateKeyError as exc:
        raise ConflictError("A document with identical content and version already exists") from exc

    folder = settings.documents_dir / str(doc["_id"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"v{version}{ext}"
    path.write_bytes(content)
    doc["storage_path"] = str(path)
    db.knowledge_documents.update_one({"_id": doc["_id"]}, {"$set": {"storage_path": str(path)}})

    try:
        count = _index_document(db, doc, settings, embedder)
    except Exception as exc:
        db.knowledge_documents.update_one(
            {"_id": doc["_id"]}, {"$set": {"status": "failed", "updated_at": _now()}}
        )
        log_event(db, "document.upload", "failure", actor_id=admin["_id"], actor_role=admin["role"],
                  resource_type="document", resource_id=str(doc["_id"]),
                  details={"error": type(exc).__name__})
        if isinstance(exc, ValidationFailure):
            raise
        logger.error("document_indexing_failed", document_id=str(doc["_id"]), error=type(exc).__name__)
        raise ValidationFailure("Document could not be indexed") from exc

    db.knowledge_documents.update_one(
        {"_id": doc["_id"]},
        {"$set": {"status": "active", "chunk_count": count, "updated_at": _now()}},
    )
    # Archive older versions so retrieval only sees the newest policy text.
    for old in db.knowledge_documents.find({"title": title, "version": {"$lt": version},
                                            "status": "active"}):
        _remove_chunks(db, old["_id"], embedder, settings)
        db.knowledge_documents.update_one(
            {"_id": old["_id"]}, {"$set": {"status": "archived", "chunk_count": 0,
                                           "updated_at": _now()}}
        )
    doc.update(status="active", chunk_count=count)
    _audit(db, "document.upload", admin, doc, version=version, chunks=count)
    return db.knowledge_documents.find_one({"_id": doc["_id"]})


def delete_document(
    db: Database, admin: dict[str, Any], document_id: str, settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> None:
    settings = settings or get_settings()
    embedder = embedder or get_embedder()
    doc = get_document_raw(db, document_id)
    _remove_chunks(db, doc["_id"], embedder, settings)
    shutil.rmtree(settings.documents_dir / str(doc["_id"]), ignore_errors=True)
    db.knowledge_documents.delete_one({"_id": doc["_id"]})
    _audit(db, "document.delete", admin, doc, title=doc["title"], version=doc["version"])


def reindex_document(
    db: Database, admin: dict[str, Any], document_id: str, settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> dict[str, Any]:
    """Re-extract and re-embed a stored document (e.g. after a chunking change)."""
    settings = settings or get_settings()
    embedder = embedder or get_embedder()
    doc = get_document_raw(db, document_id)
    if doc["status"] not in {"active", "failed"}:
        raise ValidationFailure("Only active or failed documents can be re-indexed")
    if not Path(doc["storage_path"]).is_file():
        raise ValidationFailure("Stored file is missing")
    _remove_chunks(db, doc["_id"], embedder, settings)
    count = _index_document(db, doc, settings, embedder)
    db.knowledge_documents.update_one(
        {"_id": doc["_id"]}, {"$set": {"status": "active", "chunk_count": count, "updated_at": _now()}}
    )
    _audit(db, "document.reindex", admin, doc, chunks=count)
    return db.knowledge_documents.find_one({"_id": doc["_id"]})


def rebuild_index(
    db: Database, admin: dict[str, Any], settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> int:
    """Recreate the FAISS index from the chunks stored in MongoDB (e.g. after changing
    the embedding model or losing the index file)."""
    settings = settings or get_settings()
    embedder = embedder or get_embedder()
    store = get_store(embedder.dim, settings)
    store.reset()
    total = 0
    batch: list[dict[str, Any]] = []

    def flush() -> None:
        nonlocal total
        if batch:
            store.add([c["faiss_id"] for c in batch], embedder.embed([c["text"] for c in batch]))
            total += len(batch)
            batch.clear()

    for chunk in db.knowledge_chunks.find({}, {"faiss_id": 1, "text": 1}):
        batch.append(chunk)
        if len(batch) >= _EMBED_BATCH:
            flush()
    flush()
    log_event(db, "document.rebuild_index", "success", actor_id=admin["_id"],
              actor_role=admin["role"], details={"vectors": total})
    return total


# ---- Queries ---------------------------------------------------------------------------------
def get_document_raw(db: Database, document_id: str) -> dict[str, Any]:
    doc = db.knowledge_documents.find_one({"_id": _oid(document_id)})
    if not doc:
        raise NotFoundError("Document not found")
    return doc


def can_view(user: dict[str, Any], doc: dict[str, Any]) -> bool:
    if user["role"] == Role.ADMIN.value:
        return True
    return doc["status"] == "active" and user["role"] in doc.get("allowed_roles", [])


def get_document(db: Database, user: dict[str, Any], document_id: str) -> dict[str, Any]:
    doc = get_document_raw(db, document_id)
    if not can_view(user, doc):
        raise NotFoundError("Document not found")
    return doc


def list_documents(
    db: Database, user: dict[str, Any], doc_type: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {}
    if user["role"] != Role.ADMIN.value:
        query.update({"status": "active", "allowed_roles": user["role"]})
    elif status:
        query["status"] = status
    if doc_type:
        query["doc_type"] = doc_type
    return list(db.knowledge_documents.find(query).sort([("title", 1), ("version", -1)]))
