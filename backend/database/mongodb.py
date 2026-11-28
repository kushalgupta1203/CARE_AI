"""MongoDB connection management (single shared client)."""

from __future__ import annotations

from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import PyMongoError

from backend.core.config import Settings, get_settings
from backend.core.exceptions import DatabaseError
from backend.observability.logging import get_logger

logger = get_logger(__name__)

_client: MongoClient | None = None


def get_client(settings: Settings | None = None) -> MongoClient:
    """Return the shared MongoClient, creating it on first use."""
    global _client
    if _client is None:
        settings = settings or get_settings()
        _client = MongoClient(
            settings.mongodb_uri.get_secret_value(),
            serverSelectionTimeoutMS=5000,
            tz_aware=True,
            appname="care-ai",
        )
    return _client


def get_database(settings: Settings | None = None) -> Database:
    """Return the application database handle."""
    settings = settings or get_settings()
    return get_client(settings)[settings.db_name]


def ping() -> None:
    """Verify the server is reachable. Raises ``DatabaseError`` otherwise."""
    try:
        get_client().admin.command("ping")
    except PyMongoError as exc:
        raise DatabaseError(f"MongoDB is unreachable: {type(exc).__name__}") from exc


def supports_transactions() -> bool:
    """True only when connected to a replica set or sharded cluster."""
    try:
        hello = get_client().admin.command("hello")
    except PyMongoError:
        return False
    return "setName" in hello or hello.get("msg") == "isdbgrid"


def close_client() -> None:
    """Close the shared client (used on application shutdown and in tests)."""
    global _client
    if _client is not None:
        _client.close()
        _client = None
