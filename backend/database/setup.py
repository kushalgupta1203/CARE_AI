"""Create the application database: collections, validators and indexes."""

from __future__ import annotations

from pymongo.database import Database

from backend.database.indexes import ensure_indexes
from backend.database.schema import VALIDATORS
from backend.observability.logging import get_logger

logger = get_logger(__name__)


def ensure_collections(db: Database) -> dict[str, str]:
    """Create each collection with its validator, or update the validator if it exists.

    Returns a mapping of collection name to ``created`` or ``updated``.
    """
    existing = set(db.list_collection_names())
    outcome: dict[str, str] = {}
    for name, validator in VALIDATORS.items():
        if name in existing:
            db.command("collMod", name, validator=validator, validationLevel="strict")
            outcome[name] = "updated"
        else:
            db.create_collection(
                name, validator=validator, validationLevel="strict", validationAction="error"
            )
            outcome[name] = "created"
        logger.info("collection_ready", collection=name, action=outcome[name])
    return outcome


def initialise_database(db: Database) -> dict[str, dict]:
    """Idempotently provision collections and indexes."""
    return {"collections": ensure_collections(db), "indexes": ensure_indexes(db)}
