"""Prometheus metrics on a private registry (safe to import repeatedly, e.g. in tests).

Labels are kept low-cardinality: route templates, never raw paths, ticket IDs or users.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest

REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter(
    "care_http_requests_total", "HTTP requests", ["method", "route", "status"], registry=REGISTRY
)
HTTP_LATENCY = Histogram(
    "care_http_request_duration_seconds", "HTTP request latency", ["route"], registry=REGISTRY,
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
AUTH_EVENTS = Counter(
    "care_auth_events_total", "Authentication events", ["event"], registry=REGISTRY
)
WORKFLOW_RUNS = Counter(
    "care_workflow_runs_total", "AI workflow runs finished", ["outcome"], registry=REGISTRY
)
WORKFLOW_DURATION = Histogram(
    "care_workflow_active_seconds", "Active compute time per workflow", registry=REGISTRY,
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160),
)
NODE_DURATION = Histogram(
    "care_node_duration_seconds", "Duration of workflow nodes", ["node"], registry=REGISTRY,
    buckets=(0.01, 0.05, 0.25, 1, 2, 5, 10, 30),
)
LLM_CALLS = Counter("care_llm_calls_total", "LLM calls", ["node"], registry=REGISTRY)
LLM_TOKENS = Counter("care_llm_tokens_total", "LLM tokens used", ["node"], registry=REGISTRY)
TOOL_CALLS = Counter(
    "care_tool_calls_total", "Agent tool calls", ["tool", "outcome"], registry=REGISTRY
)
GUARDRAIL_BLOCKS = Counter(
    "care_guardrail_blocks_total", "Guardrail interventions", ["guard", "reason"], registry=REGISTRY
)
APPROVALS = Counter(
    "care_approvals_total", "Human approval decisions", ["decision"], registry=REGISTRY
)


def render() -> bytes:
    return generate_latest(REGISTRY)
