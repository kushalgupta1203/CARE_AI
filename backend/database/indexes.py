"""Index definitions and idempotent index creation for all collections."""

from __future__ import annotations

from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.database import Database

from backend.observability.logging import get_logger

logger = get_logger(__name__)

INDEXES: dict[str, list[IndexModel]] = {
    "users": [
        IndexModel([("email", ASCENDING)], unique=True, name="uq_email"),
        IndexModel([("role", ASCENDING), ("is_active", ASCENDING)], name="ix_role_active"),
    ],
    "refresh_tokens": [
        IndexModel([("token_hash", ASCENDING)], unique=True, name="uq_token_hash"),
        IndexModel([("user_id", ASCENDING), ("revoked", ASCENDING)], name="ix_user_revoked"),
        # Mongo removes expired tokens automatically.
        IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0, name="ttl_expires_at"),
    ],
    "grievances": [
        IndexModel([("ticket_id", ASCENDING)], unique=True, name="uq_ticket_id"),
        IndexModel([("customer_id", ASCENDING), ("created_at", DESCENDING)], name="ix_customer"),
        IndexModel([("status", ASCENDING), ("priority", ASCENDING)], name="ix_status_priority"),
        IndexModel(
            [("assigned_to", ASCENDING), ("status", ASCENDING)], name="ix_assignee_status"
        ),
        IndexModel([("category", ASCENDING)], name="ix_category"),
        IndexModel([("created_at", DESCENDING)], name="ix_created_at"),
        IndexModel([("sla_due_at", ASCENDING)], name="ix_sla_due"),
    ],
    "grievance_messages": [
        IndexModel([("grievance_id", ASCENDING), ("created_at", ASCENDING)], name="ix_thread"),
    ],
    "grievance_attachments": [
        IndexModel([("grievance_id", ASCENDING)], name="ix_grievance"),
    ],
    "agent_executions": [
        IndexModel([("grievance_id", ASCENDING), ("started_at", DESCENDING)], name="ix_grievance"),
        IndexModel([("thread_id", ASCENDING)], unique=True, name="uq_thread_id"),
        # Idempotency: one execution per key (only enforced when a key is set).
        IndexModel(
            [("idempotency_key", ASCENDING)],
            unique=True,
            partialFilterExpression={"idempotency_key": {"$type": "string"}},
            name="uq_idempotency_key",
        ),
        IndexModel([("status", ASCENDING)], name="ix_status"),
        # At most one running / awaiting-approval workflow per grievance. ``active`` is
        # set while a run is live and removed when it finishes.
        IndexModel(
            [("grievance_id", ASCENDING)],
            unique=True,
            partialFilterExpression={"active": True},
            name="uq_active_per_grievance",
        ),
    ],
    "agent_approvals": [
        IndexModel([("grievance_id", ASCENDING), ("created_at", DESCENDING)], name="ix_grievance"),
        IndexModel([("execution_id", ASCENDING)], name="ix_execution"),
        IndexModel([("decision", ASCENDING)], name="ix_decision"),
    ],
    "knowledge_documents": [
        IndexModel(
            [("sha256", ASCENDING), ("version", ASCENDING)],
            unique=True,
            partialFilterExpression={"sha256": {"$type": "string"}},
            name="uq_sha256_version",
        ),
        IndexModel([("doc_type", ASCENDING), ("status", ASCENDING)], name="ix_type_status"),
        IndexModel([("title", ASCENDING), ("version", DESCENDING)], name="ix_title_version"),
    ],
    "knowledge_chunks": [
        IndexModel(
            [("document_id", ASCENDING), ("document_version", ASCENDING), ("chunk_index", ASCENDING)],
            unique=True,
            name="uq_doc_chunk",
        ),
        IndexModel([("faiss_id", ASCENDING)], unique=True, name="uq_faiss_id"),
    ],
    "audit_logs": [
        IndexModel([("created_at", DESCENDING)], name="ix_created_at"),
        IndexModel([("actor_id", ASCENDING), ("created_at", DESCENDING)], name="ix_actor"),
        IndexModel([("action", ASCENDING), ("created_at", DESCENDING)], name="ix_action"),
        IndexModel([("resource_type", ASCENDING), ("resource_id", ASCENDING)], name="ix_resource"),
    ],
    "feedback": [
        IndexModel([("grievance_id", ASCENDING)], unique=True, name="uq_grievance"),
        IndexModel([("customer_id", ASCENDING)], name="ix_customer"),
    ],
}


def ensure_indexes(db: Database) -> dict[str, list[str]]:
    """Create every index (idempotent). Returns created/ensured names per collection."""
    result: dict[str, list[str]] = {}
    for collection, models in INDEXES.items():
        result[collection] = db[collection].create_indexes(models)
        logger.info("indexes_ensured", collection=collection, count=len(models))
    return result
