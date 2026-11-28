"""MongoDB collection schemas (JSON Schema validators) for CARE AI.

One database, eleven collections. Validators enforce required fields, types and
enumerations at the database layer as a second line of defence behind the
Pydantic models. Additional properties are allowed so later modules can add
fields without a migration.
"""

from __future__ import annotations

from typing import Any

# ---- Shared enumerations (keep in sync with the Pydantic models) -------------
ROLES = ["customer", "support_agent", "admin"]
SENDER_ROLES = [*ROLES, "ai_agent", "system"]
GRIEVANCE_STATUSES = [
    "submitted",
    "under_review",
    "awaiting_customer",
    "pending_approval",
    "escalated",
    "resolved",
    "closed",
    "reopened",
    "rejected",
]
PRIORITIES = ["low", "medium", "high", "critical"]
SEVERITIES = ["minor", "moderate", "major", "critical"]
MESSAGE_TYPES = ["public", "internal_note"]
EXECUTION_STATUSES = [
    "running",
    "awaiting_approval",
    "completed",
    "failed",
    "cancelled",
    "timed_out",
]
APPROVAL_DECISIONS = ["pending", "approved", "rejected", "modified"]
DOCUMENT_TYPES = [
    "warranty_policy",
    "refund_policy",
    "replacement_policy",
    "service_sop",
    "product_manual",
    "faq",
    "escalation_policy",
    "sla",
    "other",
]
DOCUMENT_STATUSES = ["processing", "active", "archived", "failed"]
AUDIT_OUTCOMES = ["success", "failure", "denied"]

# ---- Reusable field fragments -------------------------------------------------
_OID: dict[str, Any] = {"bsonType": "objectId"}
_OID_OR_NULL: dict[str, Any] = {"bsonType": ["objectId", "null"]}
_DATE: dict[str, Any] = {"bsonType": "date"}
_DATE_OR_NULL: dict[str, Any] = {"bsonType": ["date", "null"]}
_STR: dict[str, Any] = {"bsonType": "string"}
_STR_OR_NULL: dict[str, Any] = {"bsonType": ["string", "null"]}
_OBJ: dict[str, Any] = {"bsonType": "object"}
_OBJ_OR_NULL: dict[str, Any] = {"bsonType": ["object", "null"]}
_BOOL: dict[str, Any] = {"bsonType": "bool"}
_NUM: dict[str, Any] = {"bsonType": ["int", "long", "double", "decimal"]}
_NUM_OR_NULL: dict[str, Any] = {"bsonType": ["int", "long", "double", "decimal", "null"]}
_CONFIDENCE: dict[str, Any] = {
    "bsonType": ["double", "int", "null"],
    "minimum": 0,
    "maximum": 1,
}


def _enum(values: list[str]) -> dict[str, Any]:
    return {"bsonType": "string", "enum": values}


def _enum_or_null(values: list[str]) -> dict[str, Any]:
    return {"bsonType": ["string", "null"], "enum": [*values, None]}


def _array(items: dict[str, Any] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"bsonType": "array"}
    if items is not None:
        spec["items"] = items
    return spec


def _schema(required: list[str], properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "$jsonSchema": {
            "bsonType": "object",
            "required": required,
            "properties": properties,
        }
    }


_STATUS_HISTORY_ITEM: dict[str, Any] = {
    "bsonType": "object",
    "required": ["status", "changed_at"],
    "properties": {
        "status": _enum(GRIEVANCE_STATUSES),
        "changed_by": _OID_OR_NULL,
        "changed_at": _DATE,
        "reason": _STR_OR_NULL,
    },
}

# ---- Collection validators -----------------------------------------------------
VALIDATORS: dict[str, dict[str, Any]] = {
    "users": _schema(
        ["email", "password_hash", "full_name", "role", "is_active", "created_at"],
        {
            "email": {"bsonType": "string", "pattern": r"^[^@\s]+@[^@\s]+\.[^@\s]+$"},
            "password_hash": {"bsonType": "string", "minLength": 20},
            "full_name": {"bsonType": "string", "minLength": 1, "maxLength": 120},
            "phone": _STR_OR_NULL,
            "role": _enum(ROLES),
            "is_active": _BOOL,
            "last_login_at": _DATE_OR_NULL,
            "created_at": _DATE,
            "updated_at": _DATE,
        },
    ),
    "refresh_tokens": _schema(
        ["user_id", "token_hash", "expires_at", "revoked", "created_at"],
        {
            "user_id": _OID,
            "token_hash": {"bsonType": "string", "minLength": 32},
            "expires_at": _DATE,
            "revoked": _BOOL,
            "revoked_at": _DATE_OR_NULL,
            "created_at": _DATE,
        },
    ),
    "grievances": _schema(
        [
            "ticket_id",
            "customer_id",
            "category",
            "subject",
            "description",
            "status",
            "priority",
            "status_history",
            "created_at",
            "updated_at",
        ],
        {
            "ticket_id": {"bsonType": "string", "pattern": r"^CARE-\d{8}-[A-Z0-9]{6}$"},
            "customer_id": _OID,
            "assigned_to": _OID_OR_NULL,
            "category": {"bsonType": "string", "minLength": 1, "maxLength": 80},
            "subject": {"bsonType": "string", "minLength": 1, "maxLength": 200},
            "description": {"bsonType": "string", "minLength": 1, "maxLength": 10000},
            "status": _enum(GRIEVANCE_STATUSES),
            "priority": _enum(PRIORITIES),
            "severity": _enum_or_null(SEVERITIES),
            "order_reference": _STR_OR_NULL,
            "status_history": _array(_STATUS_HISTORY_ITEM),
            # Agent recommendation and executed outcome are stored separately.
            "proposed_resolution": _OBJ_OR_NULL,
            "actual_resolution": _OBJ_OR_NULL,
            "reopen_count": {"bsonType": ["int", "long"], "minimum": 0},
            "sla_due_at": _DATE_OR_NULL,
            "resolved_at": _DATE_OR_NULL,
            "closed_at": _DATE_OR_NULL,
            "created_at": _DATE,
            "updated_at": _DATE,
        },
    ),
    "grievance_messages": _schema(
        ["grievance_id", "sender_id", "sender_role", "message_type", "body", "created_at"],
        {
            "grievance_id": _OID,
            "sender_id": _OID_OR_NULL,
            "sender_role": _enum(SENDER_ROLES),
            # internal_note messages must never be returned to customers.
            "message_type": _enum(MESSAGE_TYPES),
            "body": {"bsonType": "string", "minLength": 1, "maxLength": 10000},
            "attachment_ids": _array(_OID),
            "created_at": _DATE,
        },
    ),
    "grievance_attachments": _schema(
        [
            "grievance_id",
            "uploaded_by",
            "filename",
            "content_type",
            "size_bytes",
            "storage_path",
            "created_at",
        ],
        {
            "grievance_id": _OID,
            "uploaded_by": _OID,
            "filename": _STR,
            "content_type": _STR,
            "size_bytes": {"bsonType": ["int", "long"], "minimum": 0},
            "sha256": _STR_OR_NULL,
            "storage_path": _STR,
            "created_at": _DATE,
        },
    ),
    "agent_executions": _schema(
        ["grievance_id", "thread_id", "status", "started_at"],
        {
            "grievance_id": _OID,
            # LangGraph checkpoint thread; checkpoints live in the checkpointer's
            # own collections, referenced here rather than embedded.
            "thread_id": _STR,
            "idempotency_key": _STR_OR_NULL,
            "status": _enum(EXECUTION_STATUSES),
            "current_node": _STR_OR_NULL,
            "steps": _array(_OBJ),
            "classification": _OBJ_OR_NULL,
            "confidence": _CONFIDENCE,
            "llm_calls": {"bsonType": ["int", "long"], "minimum": 0},
            "tokens_used": {"bsonType": ["int", "long"], "minimum": 0},
            "error": _STR_OR_NULL,
            "started_at": _DATE,
            "completed_at": _DATE_OR_NULL,
        },
    ),
    "agent_approvals": _schema(
        ["grievance_id", "execution_id", "proposed_action", "decision", "created_at"],
        {
            "grievance_id": _OID,
            "execution_id": _OID,
            "proposed_action": _OBJ,
            "decision": _enum(APPROVAL_DECISIONS),
            "decided_by": _OID_OR_NULL,
            "decided_at": _DATE_OR_NULL,
            "comment": _STR_OR_NULL,
            "modified_action": _OBJ_OR_NULL,
            "created_at": _DATE,
        },
    ),
    "knowledge_documents": _schema(
        [
            "title",
            "doc_type",
            "version",
            "status",
            "filename",
            "storage_path",
            "uploaded_by",
            "created_at",
        ],
        {
            "title": {"bsonType": "string", "minLength": 1, "maxLength": 200},
            "doc_type": _enum(DOCUMENT_TYPES),
            "version": {"bsonType": ["int", "long"], "minimum": 1},
            "status": _enum(DOCUMENT_STATUSES),
            "filename": _STR,
            "content_type": _STR_OR_NULL,
            "size_bytes": {"bsonType": ["int", "long"], "minimum": 0},
            "sha256": _STR_OR_NULL,
            "storage_path": _STR,
            "allowed_roles": _array(_enum(ROLES)),
            "chunk_count": {"bsonType": ["int", "long"], "minimum": 0},
            "metadata": _OBJ_OR_NULL,
            "uploaded_by": _OID,
            "created_at": _DATE,
            "updated_at": _DATE,
        },
    ),
    "knowledge_chunks": _schema(
        ["document_id", "document_version", "chunk_index", "text", "faiss_id", "created_at"],
        {
            "document_id": _OID,
            "document_version": {"bsonType": ["int", "long"], "minimum": 1},
            "chunk_index": {"bsonType": ["int", "long"], "minimum": 0},
            "text": {"bsonType": "string", "minLength": 1},
            "faiss_id": {"bsonType": ["int", "long"]},
            "page": {"bsonType": ["int", "long", "null"]},
            "metadata": _OBJ_OR_NULL,
            "created_at": _DATE,
        },
    ),
    "audit_logs": _schema(
        ["action", "outcome", "created_at"],
        {
            "actor_id": _OID_OR_NULL,
            "actor_role": _STR_OR_NULL,
            "action": {"bsonType": "string", "minLength": 1},
            "outcome": _enum(AUDIT_OUTCOMES),
            "resource_type": _STR_OR_NULL,
            "resource_id": _STR_OR_NULL,
            "ip_address": _STR_OR_NULL,
            "details": _OBJ_OR_NULL,
            "created_at": _DATE,
        },
    ),
    "feedback": _schema(
        ["grievance_id", "customer_id", "rating", "created_at"],
        {
            "grievance_id": _OID,
            "customer_id": _OID,
            "rating": {"bsonType": ["int", "long"], "minimum": 1, "maximum": 5},
            "comment": _STR_OR_NULL,
            "created_at": _DATE,
        },
    ),
}

COLLECTION_NAMES: tuple[str, ...] = tuple(VALIDATORS)
