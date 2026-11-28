"""Assembles the grievance StateGraph.

intake -> classification -> investigation -> knowledge -> resolution -> reflection
       -> compliance -> request_approval -> await_approval (human interrupt)
       -> execute | reject -> notify -> END
with ``escalate`` and ``ask_info`` reachable through conditional edges.
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from backend.agents.budget import ExecutionBudget
from backend.workflows import edges
from backend.workflows.nodes import GraphDeps, build_nodes
from backend.workflows.state import GrievanceState


def build_graph(deps: GraphDeps, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    g = StateGraph(GrievanceState)
    for name, fn in build_nodes(deps).items():
        g.add_node(name, fn)

    g.add_edge(START, "intake")
    g.add_conditional_edges("intake", edges.after_intake,
                            ["escalate", "ask_info", "classification"])
    g.add_conditional_edges("classification", edges.after_classification,
                            ["escalate", "investigation"])
    g.add_conditional_edges("investigation", edges.or_escalate("knowledge"),
                            ["escalate", "knowledge"])
    g.add_conditional_edges("knowledge", edges.or_escalate("resolution"),
                            ["escalate", "resolution"])
    g.add_conditional_edges("resolution", edges.after_resolution, ["escalate", "reflection"])
    g.add_conditional_edges("reflection", edges.or_escalate("compliance"),
                            ["escalate", "compliance"])
    g.add_conditional_edges("compliance", edges.after_compliance,
                            ["escalate", "request_approval"])
    g.add_conditional_edges("request_approval", edges.or_escalate("await_approval"),
                            ["escalate", "await_approval"])
    g.add_conditional_edges("await_approval", edges.after_approval,
                            ["execute", "reject", "escalate"])
    g.add_conditional_edges("execute", edges.or_escalate("notify_resolved"),
                            ["escalate", "notify_resolved"])
    g.add_edge("reject", "notify_rejected")
    g.add_edge("escalate", "notify_escalated")
    g.add_edge("ask_info", "notify_info")
    for name in ("notify_resolved", "notify_rejected", "notify_escalated", "notify_info"):
        g.add_edge(name, END)
    return g.compile(checkpointer=checkpointer)


def initial_state(
    grievance: dict[str, Any], customer_email: str, execution_id: str, budget: ExecutionBudget
) -> GrievanceState:
    return {
        "grievance_id": str(grievance["_id"]),
        "ticket_id": grievance["ticket_id"],
        "customer_id": str(grievance["customer_id"]),
        "customer_email": customer_email,
        "category_hint": grievance["category"],
        "subject": grievance["subject"],
        "description": grievance["description"],
        "order_reference": grievance.get("order_reference"),
        "reopen_count": grievance.get("reopen_count", 0),
        "execution_id": execution_id,
        "confidence": {},
        "degraded": [],
        "approval_status": "none",
        "budget": budget.to_dict(),
        "trace": [],
        "message_posted": False,
        "executed": False,
        "error": None,
    }
