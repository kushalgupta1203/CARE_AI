"""Guarded tool dispatcher: every agent tool call goes through ``invoke_tool``."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from pymongo.errors import PyMongoError
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_fixed

from backend.agents.context import AgentContext
from backend.core.exceptions import CareAIError
from backend.guardrails.tool_guard import authorize_tool
from backend.observability.logging import get_logger
from backend.tools import customer_tools, escalation_tools, policy_tools

logger = get_logger(__name__)


class ToolError(CareAIError):
    """A permitted tool failed. Callers degrade gracefully or escalate."""


def _dispatch(name: str, ctx: AgentContext, kwargs: dict[str, Any]) -> Any:
    handlers: dict[str, Callable[[], Any]] = {
        "get_customer_profile": lambda: customer_tools.get_customer_profile(
            ctx.db, kwargs["customer_id"]
        ),
        "get_customer_history": lambda: customer_tools.get_customer_history(
            ctx.db, kwargs["customer_id"], kwargs.get("exclude_ticket")
        ),
        "search_policies": lambda: policy_tools.search_policies(
            ctx.db, kwargs["query"], ctx.settings, kwargs.get("doc_types")
        ),
        "recommend_escalation": lambda: escalation_tools.recommend_escalation(kwargs["reasons"]),
    }
    return handlers[name]()


@retry(
    retry=retry_if_exception_type(PyMongoError),
    stop=stop_after_attempt(2),
    wait=wait_fixed(0.2),
    reraise=True,
)
def _run_with_retry(name: str, ctx: AgentContext, kwargs: dict[str, Any]) -> Any:
    return _dispatch(name, ctx, kwargs)


def invoke_tool(agent: str, name: str, ctx: AgentContext, **kwargs: Any) -> Any:
    """Authorise (allow-list), execute with retry, log, and wrap failures in ``ToolError``.
    Raises ``ToolDenied`` (not wrapped) if the agent may not use the tool."""
    authorize_tool(agent, name)
    start = time.perf_counter()
    entry: dict[str, Any] = {"agent": agent, "tool": name, "ok": True}
    try:
        return _run_with_retry(name, ctx, kwargs)
    except Exception as exc:
        entry.update(ok=False, error=type(exc).__name__)
        logger.warning("tool_failed", agent=agent, tool=name, error=type(exc).__name__)
        raise ToolError(f"Tool '{name}' failed: {type(exc).__name__}") from exc
    finally:
        entry["duration_ms"] = round((time.perf_counter() - start) * 1000, 1)
        ctx.tool_log.append(entry)
