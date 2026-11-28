# 14 - Support Agent Guide: What You See and What You Can Test

Point of view: a staff member who handles tickets and decides on AI recommendations. Role name: `support_agent`.

An admin must create this account (`POST /users`, role `support_agent`). Support agents cannot be created by registration.

---

## 1. Pages for a support agent

| Group | Page | Purpose |
|---|---|---|
| Support | Ticket queue (default) | Filter and open tickets |
| Support | AI approvals | Pending AI recommendations |
| Support | Documents | View documents, test search (no upload or delete) |
| Support | Analytics | Business and AI numbers |
| Account | Log out | |

A support agent does **not** see the Audit log page or the admin items (upload, delete, rebuild, assign, per-node performance).

## 2. Ticket queue

Filters: status, priority, category, and a checkbox "Assigned to me". Table columns: ticket, status, priority, severity, category, subject, SLA due, created. Up to 200 rows, newest first.

Below the table: **Open ticket** text box. Paste a ticket id such as `CARE-20261127-XXXXXX`.

### Ticket detail header
Status, priority, severity (visible to staff), SLA due, description, customer id, order reference, assignee.

### Tab 1: AI review
| Element | Meaning |
|---|---|
| Button **Run AI workflow** | Starts a run (disabled while one is running). Same as `POST /agent/grievances/{t}/run` |
| Button Refresh | Reloads state. While a run is active, the page polls every 2 seconds |
| "Latest run: status, outcome, N LLM calls" | Status: running, awaiting_approval, completed, failed. Outcome: resolved, rejected, escalated, awaiting_customer |
| "Workflow note" | The `error` field, for example `budget_exceeded:timeout` |
| "Degraded steps" | Fallbacks used, for example `classification:rules` |
| Classification line | Category, severity, priority, confidence |
| **Proposed resolution (not yet executed)** | Action, summary, refund amount if present, citations (title, version, first 200 characters) |
| Compliance line | passed or FAILED with issues |
| **Approval form** (only when `awaiting_approval`) | Comment, **refund amount field if the AI proposed a refund without an amount**, buttons Approve and Reject |
| Expander **Workflow steps** | Table: node, milliseconds, LLM calls, error |

### Tab 2: Conversation
All messages including internal notes (marked). Form to send either **Reply to customer** (public) or **Internal note**. Attachments listed.

### Tab 3: Actions
| Form | Effect |
|---|---|
| Change status + reason | Follows the transition table; `resolved` and `reopened` are refused here |
| Update priority | Recalculates SLA due date |
| Escalate + reason (3+ chars) | Status `escalated` |
| Resolve manually | Action, summary, optional refund amount; resolves without the AI. Refund above 100 is refused for support agents |
| Assign | Not shown (admin only) |

### Tab 4: Timeline and history
Merged status changes and messages, with reasons (staff see reasons). Expander "Customer's other tickets" lists the customer's history.

## 3. AI approvals page
Cards for each pending recommendation: ticket, proposed action, "(admin required)" tag when a refund is above the limit, waiting-since time. The **Review** button remembers the ticket; then open the Ticket queue page, which pre-fills it.

## 4. Documents page (read-only for support agents)
Lists documents that are active and readable by the `support_agent` role: title, version, type, status, chunk count. **Test a search** box shows `sufficient`, confidence, reason, and the first 250 characters of each citation. This is the best place to see what the AI would see.

## 5. Analytics page
Tickets total, open, escalated, SLA overdue; resolved, average resolution hours, SLA met rate, average rating; bar charts by status, priority, category and AI outcomes; AI executions, approval rate, injection flagged, degraded runs. The per-node performance table is admin only.

---

## 6. What a support agent CAN and CANNOT do

| Can | Cannot |
|---|---|
| See all tickets and filter them | Assign tickets (admin) |
| Read and write public replies and internal notes | Create users, change roles, deactivate users |
| Change status (valid transitions) and priority | Upload, delete, reindex documents |
| Escalate | Read the audit log or Prometheus metrics |
| Run the AI workflow | Approve a refund above `REFUND_AUTO_LIMIT` (default 100) |
| Approve or reject AI recommendations | Set status `resolved` or `reopened` through the status form |
| Resolve manually (refund up to 100) | Reopen tickets (customer only) |
| View customer history | Post as a customer |
| Search documents (allowed ones) | See `/admin/agent-performance` |

---

## 7. Test scenarios

Preconditions: an admin created your support agent account; policies uploaded; a customer ticket exists.

### S1. Login and navigation
1. Log in as the support agent.
   Expected: sidebar role "support agent"; pages Ticket queue, AI approvals, Documents, Analytics; no Audit log.
2. Open Documents.
   Expected: no upload form, no Delete buttons, no Rebuild button.

### S2. Queue and filters
1. Filter status `escalated`, then priority `high`, then category `refund`.
   Expected: table narrows each time.
2. Tick "Assigned to me".
   Expected: only tickets assigned to you (probably none until an admin assigns).

### S3. Review an AI recommendation and approve (non-refund)
1. Customer submits a defect complaint (see `12_CUSTOMER_GUIDE.md`, C2). Open the ticket.
2. AI review tab.
   Expected: classification with confidence; proposal such as replacement or repair; citations with policy titles; compliance passed; status `awaiting_approval`; approval form visible.
3. Open **Workflow steps**.
   Expected: nodes intake, classification, investigation, knowledge, resolution, reflection, compliance, request_approval, with timings.
4. Write a comment and click **Approve**.
   Expected: "Decision recorded. The workflow is resuming." After a few seconds the run is `completed`, outcome `resolved`, and the ticket status is `resolved`.
5. Check Conversation.
   Expected: an `ai agent` message to the customer.

### S4. Refund with the approver-entered amount
1. Use a complaint that produces a refund proposal.
   Expected: the proposal shows no refund amount, and the form shows **Refund amount to approve**.
2. Click Approve with amount 0.
   Expected: warning "Enter the refund amount before approving."
3. Enter 80 and Approve.
   Expected: success; ticket resolved with refund amount 80 in the resolution.
4. Repeat with amount 250.
   Expected: error "Refunds above 100 require admin approval" (403). The approval stays pending. Ask an admin to approve.

### S5. Reject
1. On another pending proposal, click Reject with a comment.
   Expected: ticket returns to `under_review`; the proposal is cleared from the ticket; the customer gets a "still under review" message. The rejected proposal is kept in the history.

### S6. Double decision
1. Open the same pending ticket in two browser windows. Approve in one, then approve in the other.
   Expected: the second shows an error such as "No AI workflow is awaiting approval" or "This approval was already decided".

### S7. Escalated cases
1. Open a ticket the AI escalated (safety text, injection text, low confidence).
   Expected: status `escalated`; the status history reason starts with "AI workflow:" and lists reasons; no pending proposal.
2. Add an internal note, then use **Resolve manually** with action `replacement`.
   Expected: ticket becomes `resolved`; the customer cannot see your note.

### S8. Run, re-run and idempotency
1. On a ticket without a run, click **Run AI workflow**.
   Expected: "Workflow started"; page polls until finished.
2. Click it again while running.
   Expected: the button is disabled; via API the same execution is returned with `created=false`.
3. Try Run on a `resolved` ticket (API).
   Expected: 422 "already in a final state".

### S9. Status and priority controls
1. Change a `submitted` ticket to `resolved`.
   Expected: error telling you to use the resolution endpoints.
2. Change `under_review` to `awaiting_customer` with a reason.
   Expected: success, history updated.
3. Change `resolved` to `under_review`.
   Expected: error "Cannot move from 'resolved' to 'under_review'".
4. Change priority to `critical`.
   Expected: SLA due moves to creation time plus 4 h.

### S10. Permission denials (verify the walls)
Using Swagger or curl with your token:
1. `POST /grievances/{t}/assign` -> 403.
2. `POST /users` -> 403.
3. `POST /documents` (upload) -> 403.
4. `GET /admin/audit-logs` -> 403. (The attempts are logged as `authz.denied`; an admin can see them.)
5. `GET /admin/analytics` -> 200 (staff allowed).

### S11. Documents search
1. Search "refund for defective phone".
   Expected: `sufficient=True`, confidence around 0.5 or above, citations from the Refund Policy.
2. Search "recipe for pasta".
   Expected: `sufficient=False`, "no sufficiently relevant policy found".

### S12. Analytics sanity
1. Note the counts, process one ticket, reload.
   Expected: totals, resolved count, AI executions and approval rate update.

---

## 8. Daily workflow cheat sheet

1. Open AI approvals; review oldest first.
2. For each: read the customer text, the proposal, the citations and compliance; decide.
3. Check the Queue filter `escalated` for human-only cases.
4. Check `awaiting_customer` tickets that have customer replies (they return to `under_review`) and click Run AI workflow again.
5. Watch SLA due times, especially `critical` and `high`.
