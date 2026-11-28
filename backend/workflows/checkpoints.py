"""Workflow checkpointing in MongoDB (langgraph-checkpoint-mongodb).

Checkpoints live in the saver's own ``checkpoints`` / ``checkpoint_writes`` collections.
``agent_executions.thread_id`` is the reference to them, so grievance records never
embed checkpoint data.
"""

from __future__ import annotations

from langgraph.checkpoint.mongodb import MongoDBSaver
from pymongo.database import Database


def get_checkpointer(db: Database) -> MongoDBSaver:
    return MongoDBSaver(db.client, db_name=db.name)
