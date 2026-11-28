# ruff: noqa: SIM102 (nested Streamlit form/button blocks read better unmerged)
"""Support agent / admin portal: queue, ticket detail, AI review, documents, analytics, audit."""
from __future__ import annotations

import time

import pandas as pd
import streamlit as st
from utils import api
from utils.ui import (
    CATEGORIES,
    OUTCOME_HELP,
    PRIORITIES,
    STATUS_HELP,
    STATUSES,
    agent_pipeline,
    fmt_time,
    page_intro,
    safe,
    show_messages,
    status_label,
)

DOC_TYPES = ["warranty_policy", "refund_policy", "replacement_policy", "service_sop",
             "product_manual", "faq", "escalation_policy", "sla", "other"]

QUICK_FILTERS = {
    "All": None,
    "⏳ Needs approval": {"pending_approval"},
    "🚨 Escalated": {"escalated"},
    "💬 Waiting for customer": {"awaiting_customer"},
    "🔁 Reopened": {"reopened"},
    "✅ Resolved": {"resolved", "closed"},
}


def _is_admin() -> bool:
    return (api.current_user() or {}).get("role") == "admin"


# ---- Queue ------------------------------------------------------------------------------------
def queue_page() -> None:
    page_intro(
        "Ticket queue",
        "All grievances. Click a row to open the ticket and see what the AI agents did.",
        ["Use the quick filters or the drop-downs to narrow the list.",
         "**Click a row** in the table. The ticket opens below it.",
         "In the ticket, **AI review** shows the agents' work and lets you approve or reject.",
         "Support agents can change status and priority. Only admins can assign tickets."])
    rows = safe(lambda: api.get("/grievances", limit=200), [])
    me = api.current_user()["id"]
    if not rows:
        st.info("No tickets yet.")
        return
    counts = {name: sum(1 for r in rows if r["status"] in wanted)
              for name, wanted in QUICK_FILTERS.items() if wanted}
    c = st.columns(5)
    c[0].metric("All tickets", len(rows), help="Every ticket you are allowed to see.")
    c[1].metric("Needs approval", counts["⏳ Needs approval"],
                help="The AI proposed a solution and is waiting for you. Nothing is applied "
                     "until a human approves.")
    c[2].metric("Escalated", counts["🚨 Escalated"],
                help="The AI stopped and handed these to a human (risk, injection, failed "
                     "compliance, errors).")
    c[3].metric("Waiting for customer", counts["💬 Waiting for customer"],
                help="The AI asked the customer for more information.")
    c[4].metric("Resolved", counts["✅ Resolved"], help="Finished tickets.")

    quick = st.pills("Quick filter", list(QUICK_FILTERS), default="All",
                     help="One click filter by workflow state. Combine with the drop-downs.")
    c1, c2, c3 = st.columns(3)
    priority = c1.selectbox("Priority", [""] + PRIORITIES, format_func=lambda s: s or "all",
                            help="Set by the AI classification agent. Staff can change it.")
    category = c2.selectbox("Category", [""] + CATEGORIES, format_func=lambda s: s or "all",
                            help="The topic of the grievance.")
    mine = c3.checkbox("Assigned to me", help="Only tickets an admin assigned to you.")
    wanted = QUICK_FILTERS.get(quick or "All")
    shown = [r for r in rows
             if (not wanted or r["status"] in wanted)
             and (not priority or r["priority"] == priority)
             and (not category or r["category"] == category)
             and (not mine or r.get("assigned_to") == me)]
    if not shown:
        st.info("No tickets match these filters.")
    else:
        df = pd.DataFrame([{
            "ticket": r["ticket_id"], "status": status_label(r["status"]),
            "priority": r["priority"], "severity": r.get("severity"), "category": r["category"],
            "subject": r["subject"], "SLA due": fmt_time(r.get("sla_due_at")),
            "created": fmt_time(r["created_at"]),
        } for r in shown])
        event = st.dataframe(
            df, width="stretch", hide_index=True, on_select="rerun", selection_mode="single-row",
            key="queue_table",
            column_config={
                "ticket": st.column_config.TextColumn("Ticket", help="Unique ticket ID."),
                "status": st.column_config.TextColumn("Status", help="Where the ticket is."),
                "priority": st.column_config.TextColumn(
                    "Priority", help="low, medium, high or critical. Set by the AI."),
                "severity": st.column_config.TextColumn(
                    "Severity", help="How serious the issue is (minor to critical)."),
                "SLA due": st.column_config.TextColumn(
                    "SLA due", help="Target date for resolution."),
            })
        picked = event.selection.rows
        if picked:
            st.session_state["staff_ticket"] = shown[picked[0]]["ticket_id"]
    st.divider()
    ticket_id = st.text_input("Open ticket by ID", value=st.session_state.get("staff_ticket", ""),
                              placeholder="CARE-YYYYMMDD-XXXXXX",
                              help="Click a table row above, or paste a ticket ID here.").strip()
    if ticket_id:
        st.session_state["staff_ticket"] = ticket_id
        _ticket_detail(ticket_id)


def _ticket_detail(ticket_id: str) -> None:
    g = safe(lambda: api.get(f"/grievances/{ticket_id}"))
    if not g:
        return
    st.subheader(f"{g['ticket_id']} - {g['subject']}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Status", status_label(g["status"]), help=STATUS_HELP.get(g["status"]))
    c2.metric("Priority", g["priority"], help="Set by the AI, editable under Actions.")
    c3.metric("Severity", g.get("severity") or "-", help="How serious the issue is.")
    c4.metric("SLA due", fmt_time(g.get("sla_due_at")), help="Target resolution date.")
    st.write(g["description"])
    st.caption(f"Customer {g['customer_id']} | order {g.get('order_reference') or '-'} | "
               f"assigned to {g.get('assigned_to') or 'nobody'}")
    tab_ai, tab_conv, tab_actions, tab_hist = st.tabs(
        ["🤖 AI review", "💬 Conversation", "🛠️ Actions", "🕑 Timeline and history"])
    with tab_ai:
        _ai_review(g)
    with tab_conv:
        _conversation(g)
    with tab_actions:
        _actions(g)
    with tab_hist:
        for e in safe(lambda: api.get(f"/grievances/{ticket_id}/timeline"), []):
            label = e.get("status") or e.get("sender_role", "")
            body = e.get("body") or e.get("reason") or ""
            st.write(f"`{fmt_time(e['at'])}` **{e['type']}** {label} {body}")
        customer_id = g["customer_id"]
        with st.expander("Customer's other tickets (the AI also uses these)"):
            for h in safe(lambda: api.get(f"/customers/{customer_id}/grievances"), []):
                st.write(f"{h['ticket_id']} - {status_label(h['status'])} - {h['subject']}")


def _ai_review(g: dict) -> None:
    ticket_id = g["ticket_id"]
    executions = safe(lambda: api.get(f"/agent/grievances/{ticket_id}/executions"), [])
    running = [e for e in executions if e["status"] in {"running", "pending"}]
    b1, b2, _ = st.columns([2, 1, 4])
    if b1.button("▶️ Run AI workflow", key=f"run_{ticket_id}", disabled=bool(running),
                 type="primary",
                 help="Starts the agents on this ticket: intake, classification, investigation, "
                      "policy search, resolution, reflection and compliance. Use it again after "
                      "the customer adds information."):
        if safe(lambda: api.post(f"/agent/grievances/{ticket_id}/run")):
            st.toast("AI workflow started", icon="🤖")
            time.sleep(1)
            st.rerun()
    if b2.button("🔄 Refresh", key=f"refresh_{ticket_id}", help="Reload the latest result."):
        st.rerun()
    if running:
        with st.status("The AI agents are working on this ticket...", expanded=True):
            st.write("Intake, classification, investigation, policy search, resolution, "
                     "reflection and compliance run in sequence. This takes 15 to 40 seconds.")
        time.sleep(3)
        st.rerun()
    if not executions:
        st.info("The AI has not processed this ticket yet. Press **Run AI workflow**.")
        return
    latest = safe(lambda: api.get(f"/agent/executions/{executions[0]['id']}"))
    if not latest:
        return
    outcome = latest.get("outcome") or latest["status"]
    m = st.columns(4)
    m[0].metric("Run status", latest["status"],
                help="running, awaiting_approval (paused for a human) or completed.")
    m[1].metric("Outcome", outcome.replace("_", " "), help=OUTCOME_HELP.get(outcome, "Result of the run."))
    m[2].metric("LLM calls", latest["llm_calls"],
                help="How many times a language model was called. Rule-based steps and "
                     "guardrail blocks use none.")
    conf = latest.get("confidence")
    m[3].metric("Confidence", f"{conf:.2f}" if isinstance(conf, int | float) else "-",
                help="The lowest of the classification, retrieval and resolution confidences.")
    if latest.get("input_flagged"):
        st.error("🛡️ The input guardrail flagged this text as a possible prompt-injection. "
                 "It was not sent to any language model.")
    if latest.get("error"):
        st.warning(f"Workflow note: {latest['error']}")
    if latest.get("degraded"):
        st.caption(f"Degraded steps (rule-based fallback was used): {', '.join(latest['degraded'])}")
    if latest.get("classification"):
        c = latest["classification"]
        st.markdown("##### 🏷️ Classification",
                    help="Output of the classification agent.")
        st.write(f"Category **{c.get('category')}**, severity **{c.get('severity')}**, "
                 f"priority **{c.get('priority')}**, confidence {c.get('confidence')}")
        if c.get("reasoning"):
            st.caption(c["reasoning"])
    ret = latest.get("retrieval")
    if ret:
        st.markdown("##### 📚 Policy evidence",
                    help="What the knowledge agent found in the policy documents. Evidence below "
                         "the 0.40 relevance threshold is not used.")
        st.write(f"Sufficient evidence: **{ret.get('sufficient')}** "
                 f"(confidence {round(ret.get('confidence') or 0, 2)}). "
                 f"Sources: {', '.join(ret.get('sources') or []) or 'none'}")
    proposal = latest.get("proposal")
    if proposal:
        st.markdown("##### 💡 Proposed resolution (not yet executed)",
                    help="The resolution agent only recommends. Nothing happens until a human "
                         "approves.")
        st.info(f"**{proposal.get('action')}** - {proposal.get('summary')}")
        if proposal.get("refund_amount") is not None:
            st.write(f"Refund amount: {proposal['refund_amount']}")
        if proposal.get("policy_basis"):
            st.caption(f"Policy basis: {proposal['policy_basis']}")
        for cit in proposal.get("citations") or []:
            with st.expander(f"Source: {cit.get('title')} v{cit.get('version', '?')} "
                             f"(score {cit.get('score')})"):
                st.write(cit.get("text"))
    refl = latest.get("reflection")
    if refl:
        st.markdown("##### 🪞 Reflection",
                    help="A second AI pass that critiques the proposal and may rewrite it once.")
        st.write(("Accepted as is." if refl.get("acceptable") else
                  ("Rewritten by the reflection agent." if refl.get("revised")
                   else "Problems found.")))
        if refl.get("critique"):
            st.caption(refl["critique"])
    comp = latest.get("compliance")
    if comp:
        st.markdown("##### 🛡️ Compliance",
                    help="Fixed policy rules plus an LLM review. A failed check escalates the case.")
        if comp.get("passed"):
            st.success("Passed")
        else:
            st.error("Failed")
        for issue in comp.get("issues") or []:
            st.caption(f"- {issue}")
        if comp.get("requires_admin"):
            st.warning("This amount is above the staff limit. Only an admin can approve it.")
    esc = latest.get("escalation")
    if esc and esc.get("reasons"):
        st.markdown("##### 🚨 Why it was escalated",
                    help="Reasons recorded by the escalation agent.")
        for reason in esc["reasons"]:
            st.caption(f"- {reason}")
    if latest["status"] == "awaiting_approval":
        _decision_form(ticket_id, proposal or {})
    with st.expander("🔬 How the AI handled this ticket (agent by agent)", expanded=False):
        agent_pipeline(latest.get("steps") or [])


def _decision_form(ticket_id: str, proposal: dict) -> None:
    st.markdown("##### ✋ Your decision",
                help="You are the human in the loop. Approve to let the workflow record the "
                     "resolution and notify the customer. Reject to stop it.")
    needs_amount = proposal.get("action") == "refund" and not proposal.get("refund_amount")
    with st.form(f"decision_{ticket_id}"):
        comment = st.text_input("Comment (optional)", help="Saved in the audit log.")
        amount = None
        if needs_amount:
            amount = st.number_input("Refund amount to approve", min_value=0.0, value=0.0,
                                     help="The AI cannot know order values, so you set the "
                                          "amount.")
        col1, col2 = st.columns(2)
        approve = col1.form_submit_button("✅ Approve", type="primary",
                                          help="Executes the proposal and writes to the customer.")
        reject = col2.form_submit_button("⛔ Reject",
                                         help="Stops the proposal and tells the customer.")
    if approve or reject:
        if approve and needs_amount and not amount:
            st.warning("Enter the refund amount before approving.")
        elif safe(lambda: api.post(f"/agent/grievances/{ticket_id}/decision", {
                "approve": approve, "comment": comment or None,
                "refund_amount": amount if approve and amount else None})):
            st.toast("Decision recorded. The workflow is resuming.", icon="✅")
            time.sleep(1)
            st.rerun()


def _conversation(g: dict) -> None:
    ticket_id = g["ticket_id"]
    show_messages(safe(lambda: api.get(f"/grievances/{ticket_id}/messages"), []), staff=True)
    with st.form(f"msg_{ticket_id}", clear_on_submit=True):
        body = st.text_area("Message", help="Write your message here.")
        kind = st.radio("Type", ["public", "internal_note"], horizontal=True,
                        help="Public replies are visible to the customer. Internal notes are "
                             "only for staff.",
                        format_func=lambda k: "Reply to customer" if k == "public"
                        else "Internal note (staff only)")
        if st.form_submit_button("Send", help="Adds the message to the ticket.") and body.strip():
            if safe(lambda: api.post(f"/grievances/{ticket_id}/messages",
                                     {"body": body.strip(), "message_type": kind})):
                st.rerun()
    for a in safe(lambda: api.get(f"/grievances/{ticket_id}/attachments"), []):
        st.caption(f"📎 Attachment: {a['filename']} ({a['size_bytes']} bytes)")


def _actions(g: dict) -> None:
    ticket_id = g["ticket_id"]
    st.caption("Manual controls. The AI never uses these. Every change is written to the audit log.")
    with st.form(f"status_{ticket_id}"):
        new_status = st.selectbox("Change status", STATUSES, index=STATUSES.index(g["status"]),
                                  help="Only valid transitions are accepted (for example "
                                       "resolved to reopened).")
        reason = st.text_input("Reason", help="Shown in the timeline.")
        if st.form_submit_button("Update status"):
            if safe(lambda: api.patch(f"/grievances/{ticket_id}/status",
                                      {"status": new_status, "reason": reason or None})):
                st.rerun()
    with st.form(f"prio_{ticket_id}"):
        prio = st.selectbox("Priority", PRIORITIES, index=PRIORITIES.index(g["priority"]),
                            help="Changes the SLA target.")
        if st.form_submit_button("Update priority"):
            if safe(lambda: api.patch(f"/grievances/{ticket_id}/priority", {"priority": prio})):
                st.rerun()
    with st.form(f"esc_{ticket_id}"):
        why = st.text_input("Escalation reason", help="At least 3 characters.")
        if st.form_submit_button("🚨 Escalate", help="Marks the ticket as escalated.") \
                and len(why.strip()) >= 3:
            if safe(lambda: api.post(f"/grievances/{ticket_id}/escalate", {"reason": why.strip()})):
                st.rerun()
    if _is_admin():
        users = safe(lambda: api.get("/users", limit=200), [])
        staff = {u["id"]: f"{u['full_name']} ({u['role']})" for u in users
                 if u["role"] in {"support_agent", "admin"} and u["is_active"]}
        with st.form(f"assign_{ticket_id}"):
            who = st.selectbox("Assign to", list(staff), format_func=staff.get,
                               help="Admin only. Choose an active support agent or admin.") \
                if staff else None
            if st.form_submit_button("Assign") and who:
                if safe(lambda: api.post(f"/grievances/{ticket_id}/assign", {"assignee_id": who})):
                    st.rerun()
    with st.form(f"manual_{ticket_id}"):
        st.markdown("**Resolve manually without the AI**",
                    help="Use when you decide the outcome yourself. It is recorded as a human "
                         "resolution, not an AI one.")
        action = st.text_input("Action (e.g. refund, replacement)")
        summary = st.text_area("Summary")
        amount = st.number_input("Refund amount", min_value=0.0, value=0.0,
                                 help="Refunds above the limit need an admin.")
        if st.form_submit_button("Resolve manually") and action and summary:
            if safe(lambda: api.post(f"/grievances/{ticket_id}/resolution/manual", {
                    "action": action, "summary": summary,
                    "refund_amount": amount or None})):
                st.rerun()


# ---- Approvals ------------------------------------------------------------------------------------
def approvals_page() -> None:
    page_intro(
        "AI approvals",
        "Proposals the AI prepared that wait for a human decision. This is the human-in-the-loop "
        "step.",
        ["Open an item to read the AI's reasoning, sources and compliance result.",
         "**Approve** records the resolution and notifies the customer.",
         "**Reject** stops it. Refunds above the staff limit need an admin."])
    rows = safe(lambda: api.get("/agent/approvals/pending"), [])
    if not rows:
        st.success("Nothing is waiting for approval.")
        return
    st.metric("Waiting for a decision", len(rows),
              help="Oldest first. Customers are waiting for these.")
    for r in rows:
        lock = " 🔒 admin required" if r["requires_admin"] else ""
        with st.expander(f"{r['ticket_id']} - proposed: {r['proposed_action']}{lock} "
                         f"(since {fmt_time(r['created_at'])})"):
            g = safe(lambda r=r: api.get(f"/grievances/{r['ticket_id']}"))
            if g:
                st.write(f"**{g['subject']}**: {g['description']}")
                _ai_review(g)


# ---- Documents ------------------------------------------------------------------------------------
def documents_page() -> None:
    page_intro(
        "Knowledge documents",
        "The company policies the AI searches. The knowledge agent only cites what is here.",
        ["Admins upload, delete and re-index documents.",
         "Uploading a document with an existing title creates a **new version** and archives "
         "the old one.",
         "Use **Test a search** to see what the AI would find for a question."])
    if _is_admin():
        with st.expander("⬆️ Upload a document", expanded=False):
            with st.form("upload_doc", clear_on_submit=True):
                file = st.file_uploader("File", type=["pdf", "docx", "txt", "csv", "xlsx"],
                                        help="Text is extracted, split into chunks and embedded.")
                title = st.text_input("Title (re-using a title creates a new version)",
                                      help="The same title as an existing document makes "
                                           "version 2, and version 1 is archived.")
                doc_type = st.selectbox("Type", DOC_TYPES, help="Used for filtering and citations.")
                roles = st.multiselect("Readable by", ["customer", "support_agent", "admin"],
                                       default=["support_agent", "admin"],
                                       help="Only these roles can retrieve this document.")
                if st.form_submit_button("Upload", type="primary") and file and title:
                    doc = safe(lambda: api.request(
                        "POST", "/documents", files={"file": (file.name, file.getvalue())},
                        data={"title": title, "doc_type": doc_type,
                              "allowed_roles": ",".join(roles)}))
                    if doc:
                        st.success(f"Uploaded {doc['title']} v{doc['version']} "
                                   f"({doc['chunk_count']} chunks)")
        if st.button("🔄 Rebuild search index",
                     help="Recreates the FAISS vector index from all active documents. Use it "
                          "if search results look wrong."):
            res = safe(lambda: api.post("/documents/rebuild-index"))
            if res:
                st.success(f"Index rebuilt: {res['vectors']} vectors")
    docs = safe(lambda: api.get("/documents"), [])
    if docs:
        st.dataframe(pd.DataFrame([{
            "title": d["title"], "version": d["version"], "type": d["doc_type"],
            "status": d["status"], "chunks": d["chunk_count"]} for d in docs]),
            hide_index=True, width="stretch",
            column_config={
                "chunks": st.column_config.NumberColumn(
                    "Chunks", help="Pieces the document was split into for search."),
                "status": st.column_config.TextColumn(
                    "Status", help="active documents are searched. archived ones are not."),
            })
    if _is_admin():
        for d in docs:
            if d["status"] == "active" and st.button(
                    f"🗑️ Delete {d['title']} v{d['version']}", key=f"del_{d['id']}",
                    help="Removes the document from search. Old tickets keep their citations."):
                if safe(lambda d=d: api.delete(f"/documents/{d['id']}") or True):
                    st.rerun()
    st.divider()
    st.markdown("#### 🔍 Test a search",
                help="Runs the same retrieval the knowledge agent uses.")
    query = st.text_input("Question", placeholder="refund for a defective phone",
                          help="Type a customer question. Results below the 0.40 relevance "
                               "score are treated as 'no evidence'.")
    if query and len(query) >= 2:
        res = safe(lambda: api.post("/documents/search", {"query": query}))
        if res:
            st.write(f"Sufficient evidence: **{res['sufficient']}** (confidence "
                     f"{res['confidence']}) - {res['reason']}")
            for c in res["citations"]:
                with st.expander(f"{c.get('title')} v{c.get('version')} (score {c.get('score')})"):
                    st.write(str(c.get("text", "")))


# ---- Analytics ----------------------------------------------------------------------------------------
def analytics_page() -> None:
    page_intro(
        "Analytics",
        "How the team and the AI are performing.",
        ["Top rows are ticket numbers. The AI section shows how the agents behaved.",
         "**Approval rate** is how often humans accept the AI's proposals.",
         "**Injection flagged** counts blocked prompt-injection attempts.",
         "Admins also see per-agent timing at the bottom."])
    data = safe(lambda: api.get("/admin/analytics"))
    if not data:
        return
    g, r, ai, fb = data["grievances"], data["resolution"], data["ai"], data["feedback"]
    c = st.columns(4)
    c[0].metric("Total tickets", g["total"], help="All tickets ever submitted.")
    c[1].metric("Open", g["open"], help="Not resolved or closed yet.")
    c[2].metric("Escalated", g["escalated"], help="Tickets handed to a human by the AI or staff.")
    c[3].metric("SLA overdue (open)", r["sla_overdue_open"],
                help="Open tickets past their target date.")
    c = st.columns(4)
    c[0].metric("Resolved", r["resolved"], help="Tickets with an approved resolution.")
    c[1].metric("Avg resolution (h)", r["avg_resolution_hours"] or "-",
                help="Average hours from submission to resolution.")
    c[2].metric("SLA met", r["sla_met_rate"] if r["sla_met_rate"] is not None else "-",
                help="Share of resolved tickets finished before their target date.")
    c[3].metric("Avg rating", fb["avg_rating"] or "-", help="Mean customer rating from 1 to 5.")
    tabs = st.tabs(["By status", "By priority", "By category", "AI outcomes"])
    for tab, counts in zip(tabs, (g["by_status"], g["by_priority"], g["by_category"],
                                  ai["by_outcome"]), strict=True):
        with tab:
            if counts:
                st.bar_chart(pd.Series(counts))
            else:
                st.caption("No data yet.")
    st.markdown("##### 🤖 AI workflow", help="Statistics about the agent runs.")
    c = st.columns(4)
    c[0].metric("Executions", ai["executions"], help="Number of workflow runs.")
    c[1].metric("Approval rate", ai["approval_rate"] if ai["approval_rate"] is not None else "-",
                help="Share of proposals that a human approved.")
    c[2].metric("Injection flagged", ai["injection_flagged"],
                help="Tickets blocked by the prompt-injection guardrail before any LLM call.")
    c[3].metric("Degraded runs", ai["degraded_runs"],
                help="Runs where the LLM failed and a rule-based fallback was used.")
    if _is_admin():
        perf = safe(lambda: api.get("/admin/agent-performance"), [])
        if perf:
            st.markdown("##### ⏱️ Per-agent performance",
                        help="Calls, average time and errors for each workflow step.")
            st.dataframe(pd.DataFrame(perf), hide_index=True, width="stretch")


# ---- Audit (admin) ----------------------------------------------------------------------------------------
def audit_page() -> None:
    page_intro(
        "Audit log",
        "A permanent record of who did what. Admin only.",
        ["Filter by ticket ID, an exact action such as `auth.login`, or an outcome.",
         "Approvals of AI proposals are recorded with the human who approved them.",
         "Failed logins and denied access attempts also appear here."])
    c1, c2, c3 = st.columns(3)
    resource = c1.text_input("Resource / ticket ID", help="For example a ticket ID.")
    action = c2.text_input("Action (exact, e.g. auth.login)",
                           help="Exact match, for example grievance.create or document.upload.")
    outcome = c3.text_input("Outcome (e.g. success, failure)", help="success or failure.")
    rows = safe(lambda: api.get("/admin/audit-logs", resource_id=resource, action=action,
                                outcome=outcome, limit=100), [])
    if rows:
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    else:
        st.info("No entries.")
