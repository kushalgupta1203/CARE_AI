"""Integration tests against a real MongoDB, using a disposable test database."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError, WriteError

from backend.core.config import get_settings
from backend.database.indexes import INDEXES
from backend.database.schema import COLLECTION_NAMES
from backend.database.setup import initialise_database

TEST_DB = "care_ai_test"


@pytest.fixture(scope="module")
def db() -> Iterator[Database]:
    client = MongoClient(
        get_settings().mongodb_uri.get_secret_value(),
        serverSelectionTimeoutMS=2000,
        tz_aware=True,
    )
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip("MongoDB not reachable")
    client.drop_database(TEST_DB)
    database = client[TEST_DB]
    initialise_database(database)
    yield database
    client.drop_database(TEST_DB)
    client.close()


def test_all_collections_created(db: Database) -> None:
    assert set(COLLECTION_NAMES) <= set(db.list_collection_names())
    assert len(COLLECTION_NAMES) == 11


def test_every_collection_has_indexes_defined() -> None:
    assert set(INDEXES) == set(COLLECTION_NAMES)


def test_initialise_is_idempotent(db: Database) -> None:
    summary = initialise_database(db)
    assert set(summary["collections"].values()) == {"updated"}


def test_validator_rejects_invalid_role(db: Database) -> None:
    with pytest.raises(WriteError):
        db.users.insert_one(
            {
                "email": "x@example.com",
                "password_hash": "h" * 30,
                "full_name": "X",
                "role": "superuser",
                "is_active": True,
                "created_at": datetime.now(UTC),
            }
        )


def test_unique_email_enforced(db: Database) -> None:
    doc = {
        "email": "dup@example.com",
        "password_hash": "h" * 30,
        "full_name": "Dup",
        "role": "customer",
        "is_active": True,
        "created_at": datetime.now(UTC),
    }
    db.users.insert_one(dict(doc))
    with pytest.raises(DuplicateKeyError):
        db.users.insert_one(dict(doc))


def test_ticket_id_format_and_uniqueness(db: Database) -> None:
    from bson import ObjectId

    now = datetime.now(UTC)
    base = {
        "customer_id": ObjectId(),
        "category": "billing",
        "subject": "s",
        "description": "d",
        "status": "submitted",
        "priority": "medium",
        "status_history": [{"status": "submitted", "changed_at": now}],
        "created_at": now,
        "updated_at": now,
    }
    with pytest.raises(WriteError):
        db.grievances.insert_one({**base, "ticket_id": "bad-id"})
    db.grievances.insert_one({**base, "ticket_id": "CARE-20261126-ABC123"})
    with pytest.raises(DuplicateKeyError):
        db.grievances.insert_one({**base, "ticket_id": "CARE-20261126-ABC123"})
