"""Per-workflow execution limits: iterations, LLM calls, tokens and active time.

The budget is stored in the LangGraph state as a plain dict so it survives
checkpointing. Time counts only *active compute* seconds, so a workflow waiting
days for human approval is not timed out.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from backend.core.config import Settings, get_settings
from backend.core.exceptions import CareAIError


class BudgetExceeded(CareAIError):
    """A workflow hit an execution limit (iterations, LLM calls, tokens or time)."""

    def __init__(self, limit: str, detail: str) -> None:
        super().__init__(detail)
        self.limit = limit


@dataclass
class ExecutionBudget:
    max_iterations: int
    max_llm_calls: int
    max_tokens: int
    max_seconds: float
    iterations: int = 0
    llm_calls: int = 0
    tokens: int = 0
    elapsed_seconds: float = 0.0

    @classmethod
    def new(cls, settings: Settings | None = None) -> ExecutionBudget:
        s = settings or get_settings()
        return cls(
            max_iterations=s.max_agent_iterations,
            max_llm_calls=s.max_llm_calls_per_workflow,
            max_tokens=s.token_budget,
            max_seconds=float(s.workflow_timeout_seconds),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExecutionBudget:
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    # ---- checks ---------------------------------------------------------------
    def check(self) -> None:
        if self.iterations >= self.max_iterations:
            raise BudgetExceeded("iterations", f"Reached {self.max_iterations} agent steps")
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceeded("llm_calls", f"Reached {self.max_llm_calls} LLM calls")
        if self.tokens >= self.max_tokens:
            raise BudgetExceeded("tokens", f"Reached token budget of {self.max_tokens}")
        if self.elapsed_seconds >= self.max_seconds:
            raise BudgetExceeded("timeout", f"Exceeded {self.max_seconds:g}s workflow time")

    def check_llm(self) -> None:
        """Limits that apply to an individual LLM call (not the step counter)."""
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceeded("llm_calls", f"Reached {self.max_llm_calls} LLM calls")
        if self.tokens >= self.max_tokens:
            raise BudgetExceeded("tokens", f"Reached token budget of {self.max_tokens}")
        if self.elapsed_seconds >= self.max_seconds:
            raise BudgetExceeded("timeout", f"Exceeded {self.max_seconds:g}s workflow time")

    def step(self, *, enforce: bool = True) -> None:
        """Count one agent/node step (guards against routing loops). ``enforce=False`` is
        for the escalation and notification nodes, which must always be able to run so a
        failed workflow still ends with a human and a customer message."""
        if enforce:
            self.check()
        self.iterations += 1

    def record_llm_call(self, tokens: int = 0) -> None:
        self.llm_calls += 1
        self.tokens += max(tokens, 0)

    def add_time(self, seconds: float) -> None:
        self.elapsed_seconds += max(seconds, 0.0)
