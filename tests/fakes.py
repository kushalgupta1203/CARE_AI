"""Test doubles shared across test modules."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from backend.agents.budget import ExecutionBudget
from backend.agents.llm_factory import LLMUnavailable


class FakeLLM:
    """Scripted ``StructuredLLM``. ``responses`` maps a schema class to an instance, an
    exception, or a list of those (consumed in order; the last item repeats)."""

    def __init__(self, responses: dict[type, Any] | None = None) -> None:
        self.responses: dict[type, Any] = dict(responses or {})
        self.calls: list[tuple[str, str]] = []  # (agent, user prompt)

    def structured(
        self, schema: type[BaseModel], system: str, user: str, budget: ExecutionBudget, agent: str
    ) -> Any:
        budget.check_llm()
        self.calls.append((agent, user))
        budget.record_llm_call(10)
        item = self.responses.get(schema)
        if isinstance(item, list):
            item = item.pop(0) if len(item) > 1 else item[0]
        if item is None:
            raise LLMUnavailable(f"no scripted response for {schema.__name__}")
        if isinstance(item, Exception):
            raise item
        return item

    def agents_called(self) -> list[str]:
        return [a for a, _ in self.calls]
