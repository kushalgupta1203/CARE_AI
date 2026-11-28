"""Dependencies handed to every agent (kept out of the checkpointed state)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pymongo.database import Database

from backend.agents.llm_factory import StructuredLLM
from backend.core.config import Settings


@dataclass
class AgentContext:
    db: Database
    llm: StructuredLLM
    settings: Settings
    # Tool executions made during the current node; the workflow drains this into the trace.
    tool_log: list[dict[str, Any]] = field(default_factory=list)
