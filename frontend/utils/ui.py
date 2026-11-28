"""Small shared UI helpers: labels, hover help text and reusable widgets."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import streamlit as st
from utils.api import ApiError

STATUS_ICON = {
    "submitted": "🆕", "under_review": "🔍", "awaiting_customer": "💬", "pending_approval": "⏳",
    "escalated": "🚨", "resolved": "✅", "closed": "📁", "reopened": "🔁", "rejected": "⛔",
}
STATUS_HELP = {
    "submitted": "The ticket was received. The AI assistant is about to start.",
    "under_review": "The AI assistant or a support agent is working on the ticket.",
    "awaiting_customer": "We need more information from the customer before we can continue.",
    "pending_approval": "The AI proposed a solution. A support agent or admin must approve it.",
    "escalated": "The case was handed to a human because it is risky, unclear or failed a check.",
    "resolved": "A solution was approved and recorded. The customer can rate it or reopen it.",
    "closed": "The ticket is finished.",
    "reopened": "The customer reopened a resolved ticket. It needs another look.",
    "rejected": "A human rejected the AI proposal. The customer was told.",
}
# Order used for the progress tracker shown to customers.
TRACKER = ["submitted", "under_review", "pending_approval", "resolved"]
CATEGORIES = ["billing", "refund", "delivery", "product_defect", "warranty", "service_quality",
              "account", "other"]
CATEGORY_HELP = ("Pick the closest topic. The AI classifies the ticket again on its own, "
                 "so a wrong choice here is not a problem.")
STATUSES = list(STATUS_ICON)
PRIORITIES = ["low", "medium", "high", "critical"]

# One entry per workflow step (graph node): icon, name, what it does.
AGENTS: dict[str, tuple[str, str, str]] = {
    "intake": ("📥", "Intake agent",
               "Checks the complaint has enough detail, scans it for prompt-injection and "
               "writes a short summary. If details are missing it asks the customer."),
    "classification": ("🏷️", "Classification agent",
                       "Chooses the category, severity and priority, with a confidence score. "
                       "Critical or low-confidence cases go straight to a human."),
    "investigation": ("🔎", "Investigation agent",
                      "Looks up the customer's history, past tickets and order reference "
                      "using tools. Rule-based, no LLM."),
    "knowledge": ("📚", "Knowledge agent (RAG)",
                  "Searches the company policy documents (FAISS + embeddings) and returns "
                  "cited passages. If nothing is relevant enough it says so."),
    "resolution": ("💡", "Resolution agent",
                   "Proposes an action (refund, replacement, credit, ...) based on the "
                   "policy evidence. It only recommends. Nothing is executed yet."),
    "reflection": ("🪞", "Reflection agent",
                   "Reviews the proposal like a second opinion. If it finds a problem it "
                   "rewrites the proposal once. The compliance check then sees the final "
                   "version."),
    "compliance": ("🛡️", "Compliance agent",
                   "Fixed policy rules plus an LLM review. Checks amounts, promises and "
                   "wording. Refunds above the limit need an admin."),
    "request_approval": ("📨", "Approval request",
                         "Stores the proposal and asks a human to decide."),
    "await_approval": ("⏳", "Waiting for a human",
                       "The workflow is paused here (LangGraph interrupt) until a support "
                       "agent or admin approves or rejects."),
    "execute": ("✅", "Execute",
                "Runs only after approval. Records the approved resolution on the ticket. "
                "No money is moved in this system."),
    "reject": ("⛔", "Reject", "Records that a human rejected the proposal."),
    "escalate": ("🚨", "Escalation agent",
                 "Rule-based. Hands the case to a human and records the reasons "
                 "(for example injection, critical severity, failed compliance, errors)."),
    "ask_info": ("❓", "Ask for information",
                 "The complaint was incomplete, so the customer is asked for more details."),
    "notify_resolved": ("✉️", "Communication agent (resolved)",
                        "Writes the reply to the customer. Output is checked by guardrails."),
    "notify_rejected": ("✉️", "Communication agent (rejected)",
                        "Writes the reply to the customer. Output is checked by guardrails."),
    "notify_escalated": ("✉️", "Communication agent (escalated)",
                         "Writes the reply to the customer. Output is checked by guardrails."),
    "notify_info": ("✉️", "Communication agent (need info)",
                    "Writes the request for more information. Output is checked by guardrails."),
}
OUTCOME_HELP = {
    "awaiting_approval": "The AI finished its work and is waiting for a human decision.",
    "escalated": "The AI stopped and handed the case to a human. See the reasons in the messages.",
    "awaiting_customer": "The AI needs more information from the customer.",
    "resolved": "A human approved the proposal and it was recorded.",
    "rejected": "A human rejected the proposal.",
    "approval": "Reached the human approval step.",
}


def status_label(status: str) -> str:
    return f"{STATUS_ICON.get(status, '')} {status.replace('_', ' ')}"


def fmt_time(value: Any) -> str:
    return str(value)[:16].replace("T", " ") if value else "-"


def safe(call: Callable[[], Any], default: Any = None) -> Any:
    """Run an API call; show the error in the page instead of crashing."""
    try:
        return call()
    except ApiError as exc:
        st.error(exc.message)
        return default


def page_intro(title: str, summary: str, details: list[str] | None = None) -> None:
    """Page title with a hover icon, plus a one-line summary and an optional 'tips' popover."""
    st.header(title, help=summary)
    cols = st.columns([6, 1])
    cols[0].caption(summary)
    if details:
        with cols[1].popover("ℹ️ Tips", help="Short guide to this page"):
            for line in details:
                st.markdown(f"- {line}")


def status_tracker(status: str) -> None:
    """Visual progress for the customer: where is my ticket?"""
    if status in {"escalated", "awaiting_customer", "reopened", "rejected"}:
        icon = STATUS_ICON[status]
        st.info(f"{icon} **{status.replace('_', ' ').title()}**: {STATUS_HELP[status]}")
        return
    done = {"closed": 4}.get(status, TRACKER.index(status) + 1 if status in TRACKER else 1)
    st.progress(min(done, 4) / 4)
    cols = st.columns(len(TRACKER))
    for i, step in enumerate(TRACKER):
        mark = "✅" if i < done else "⚪"
        cols[i].markdown(f"{mark} {step.replace('_', ' ')}", help=STATUS_HELP[step])


def agent_pipeline(steps: list[dict[str, Any]]) -> None:
    """Show each workflow step that ran as an expandable row with its explanation."""
    if not steps:
        st.caption("No step trace stored for this run.")
        return
    total_ms = sum(s.get("duration_ms") or 0 for s in steps)
    st.caption(f"{len(steps)} steps, {total_ms / 1000:.1f} s in total. "
               "Hover the ℹ️ icons to see what each step does.")
    for i, s in enumerate(steps, 1):
        icon, name, desc = AGENTS.get(s["node"], ("🔧", s["node"], "Workflow step"))
        calls = s.get("llm_calls") or 0
        tools = s.get("tools") or []
        who = f"{calls} LLM call(s)" if calls else "no LLM (rules / tools)"
        failed = "❌ " if s.get("error") else ""
        c = st.columns([5, 2, 2])
        c[0].markdown(f"{failed}**{i}. {icon} {name}**", help=desc)
        c[1].caption(who)
        c[2].caption(f"{(s.get('duration_ms') or 0) / 1000:.2f} s")
        if tools:
            ok = sum(1 for t in tools if t.get("ok"))
            st.caption(f"      tools: {ok}/{len(tools)} ok - "
                       + ", ".join(str(t.get("name") or t.get("tool")) for t in tools))
        if s.get("error"):
            st.error(s["error"])
        if s.get("output"):
            with st.expander("What this step produced", expanded=False):
                st.json(s["output"], expanded=2)


def agent_legend() -> None:
    """Popover listing every agent, for the staff sidebar."""
    with st.popover("🤖 Who are the AI agents?", help="What each AI agent does", width="stretch"):
        for key in ("intake", "classification", "investigation", "knowledge", "resolution",
                    "reflection", "compliance", "escalate", "notify_resolved"):
            icon, name, desc = AGENTS[key]
            st.markdown(f"**{icon} {name}**  \n{desc}")


def show_messages(messages: list[dict[str, Any]], *, staff: bool) -> None:
    if not messages:
        st.caption("No messages yet.")
    for m in messages:
        role = m["sender_role"]
        internal = m["message_type"] == "internal_note"
        avatar = "assistant" if role == "ai_agent" else ("user" if role == "customer" else "human")
        who = {"ai_agent": "🤖 CARE AI assistant", "customer": "🙋 Customer",
               "support_agent": "🧑‍💼 Support agent", "admin": "🛠️ Admin"}.get(
            role, role.replace("_", " "))
        with st.chat_message(avatar):
            tag = " · 🔒 internal note (customer cannot see this)" if internal else ""
            st.caption(f"{who}{tag} · {fmt_time(m['created_at'])}")
            st.write(m["body"])
