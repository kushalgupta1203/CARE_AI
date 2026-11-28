# 07 - API and Tool Reference ("MCP" file)

**Note on the name.** This project does not contain a Model Context Protocol (MCP) server or client. A search of the code finds no MCP usage. This file keeps the name you asked for, and documents the two interfaces that play that role:

1. **The REST API** (FastAPI): everything a client, including the Streamlit UI, can call.
2. **The internal agent tool registry**: the small set of tools the AI agents are allowed to call. This is the closest thing to an MCP tool surface, and section 9 explains how it could be exposed through MCP later.

Interactive docs while the API runs: http://localhost:8000/docs (Swagger) and http://localhost:8000/redoc.

---

## 1. Conventions

- Base URL: `http://localhost:8000`
- JSON in and out, except file uploads (`multipart/form-data`) and downloads.
- Auth: `Authorization: Bearer <access_token>` on everything except `/auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `/health`.
- Tickets are addressed by the human-readable `ticket_id` (for example `CARE-20261127-K3F9QX`), not the database id. Ticket ids are upper-cased on lookup.
- Error body: `{"detail": "message"}`. Validation errors from Pydantic come as a list under `detail`.

| Status | Meaning in this API |
|---|---|
| 200/201/202/204 | Success. 202 means "accepted, work continues in the background" (AI run, AI decision) |
| 401 | Missing, invalid or expired token; bad login |
| 403 | Authenticated but not allowed (wrong role, refund above limit for non-admin) |
| 404 | Not found, or not yours (customers get 404 for others' tickets) |
| 409 | Conflict: duplicate email, approval already decided, concurrent modification, duplicate feedback |
| 422 | Business-rule or schema validation failed |
| 503 | MongoDB unreachable |

Role abbreviations below: **C** customer, **S** support agent, **A** admin, **any** any authenticated user.

---

## 2. System

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/health` | none | Pings MongoDB. `{"status":"ok"}` |

Every response carries `X-Request-ID`. Send your own `X-Request-ID` (8 to 64 characters of letters, digits, `.`, `_`, `-`) to correlate logs.

---

## 3. Authentication

| Method | Path | Role | Body | Returns |
|---|---|---|---|---|
| POST | `/auth/register` | none | `{email, password, full_name, phone?}` | 201 `UserPublic` (role is always customer) |
| POST | `/auth/login` | none | `{email, password}` | `{access_token, refresh_token, token_type, expires_in}` |
| POST | `/auth/refresh` | none | `{refresh_token}` | new token pair; old refresh token revoked |
| POST | `/auth/logout` | none | `{refresh_token}` | 204; idempotent |

Password rule: 8 to 128 characters with at least one letter and one digit.

```bash
# login
curl -s -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"Passw0rdTest"}'

# use the token
TOKEN=eyJ...
curl -s localhost:8000/users/me -H "Authorization: Bearer $TOKEN"
```

Reusing a refresh token that was already rotated revokes all sessions of that user and returns 401.

---

## 4. Users

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/users/me` | any | Own profile |
| PATCH | `/users/me` | any | `{full_name?, phone?}` |
| POST | `/users/me/password` | any | `{current_password, new_password}`; 204; revokes all refresh tokens |
| GET | `/users` | A | Query `role`, `skip`, `limit` (max 200) |
| POST | `/users` | A | Create any role: `{email, password, full_name, role}` |
| GET | `/users/{user_id}` | A | One user |
| PATCH | `/users/{user_id}/role` | A | `{role}`; not on yourself; revokes that user's sessions |
| PATCH | `/users/{user_id}/active` | A | `{is_active}`; not on yourself; deactivation revokes sessions |

`UserPublic`: `id, email, full_name, phone, role, is_active, created_at, last_login_at`. The password hash is never returned.

Create a support agent:
```bash
curl -s -X POST localhost:8000/users -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"email":"agent@example.com","password":"Passw0rd1","full_name":"Agent One","role":"support_agent"}'
```

---

## 5. Grievances

Prefix `/grievances`. Customers only see their own tickets and only public data.

### 5.1 Create and read

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/grievances` | C | Submit. Body: `{category, subject (3-200), description (10-10000), order_reference?}`. Starts the AI workflow in the background when `AUTO_RUN_WORKFLOW=true`. Returns 201 `GrievanceOut` |
| GET | `/grievances` | any | List. Filters: `status`, `priority`, `severity`, `category`, `assigned_to` (staff only), `skip`, `limit` (max 200). Newest first |
| GET | `/grievances/{ticket_id}` | any | One ticket |
| GET | `/grievances/{ticket_id}/timeline` | any | Merged status changes and messages, oldest first. Customers get no internal notes and no status reasons |

Categories used by the UI and the classifier: `billing, refund, delivery, product_defect, warranty, service_quality, account, other`. The create endpoint accepts any short string, lower-cased.

`GrievanceOut` fields: `id, ticket_id, customer_id, assigned_to, category, subject, description, status, priority, severity, order_reference, status_history[], proposed_resolution, actual_resolution, reopen_count, sla_due_at, created_at, updated_at`.
For customers, `severity` and `proposed_resolution` are always null, and status history reasons are removed.

### 5.2 Messages and attachments

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/grievances/{t}/messages` | any | Customers see only `public` messages |
| POST | `/grievances/{t}/messages` | any | `{body, message_type}` where message_type is `public` or `internal_note`. Customers cannot create internal notes, and cannot post on closed tickets. A customer message on an `awaiting_customer` ticket moves it to `under_review` |
| POST | `/grievances/{t}/attachments` | any (owner or staff) | multipart field `file`. Types: png, jpg, jpeg, pdf, txt. Max `MAX_FILE_SIZE_MB` |
| GET | `/grievances/{t}/attachments` | any | List metadata |
| GET | `/grievances/{t}/attachments/{attachment_id}` | any | Download (`X-Content-Type-Options: nosniff`) |

```bash
curl -s -X POST localhost:8000/grievances/CARE-20261127-K3F9QX/attachments \
  -H "Authorization: Bearer $TOKEN" -F 'file=@receipt.pdf'
```

### 5.3 Staff actions

| Method | Path | Role | Body | Rule |
|---|---|---|---|---|
| POST | `/grievances/{t}/assign` | A | `{assignee_id}` | Assignee must be an active support agent. A `submitted` ticket moves to `under_review` |
| PATCH | `/grievances/{t}/status` | S, A | `{status, reason?}` | Must follow the transition table. `resolved` and `reopened` are not allowed here |
| PATCH | `/grievances/{t}/priority` | S, A | `{priority, severity?}` | Recomputes SLA due date |
| POST | `/grievances/{t}/escalate` | S, A | `{reason}` | Moves to `escalated` |
| POST | `/grievances/{t}/resolution/propose` | S, A | `{action, summary, refund_amount?, citations?, confidence?}` | Stores a proposal, status `pending_approval` |
| POST | `/grievances/{t}/resolution/decision` | S, A | `{approve, comment?}` | Decide a human-made proposal. Refuses when an AI workflow owns the proposal (use `/agent/.../decision`). Refund above limit needs admin |
| POST | `/grievances/{t}/resolution/manual` | S, A | same as propose | Staff resolves directly. Refund limit applies |
| GET | `/customers/{customer_id}/grievances` | S, A | | A customer's history |

### 5.4 Customer actions

| Method | Path | Role | Body | Rule |
|---|---|---|---|---|
| POST | `/grievances/{t}/reopen` | C (owner) | `{reason}` | Only resolved, closed or rejected; at most 3 reopens |
| POST | `/grievances/{t}/feedback` | C (owner) | `{rating 1-5, comment?}` | Only resolved or closed; one per ticket (409 on repeat) |

---

## 6. AI workflow (`/agent`, staff only)

| Method | Path | Description |
|---|---|---|
| POST | `/agent/grievances/{t}/run` | Start the workflow. 202 with `ExecutionOut`. Header `Idempotency-Key` (max 120) optional. If a run is active or the key was used, returns the existing execution with `created=false` |
| GET | `/agent/grievances/{t}/executions` | All runs for the ticket, newest first |
| GET | `/agent/executions/{execution_id}` | One run including the full `steps` trace |
| GET | `/agent/approvals/pending` | Queue of recommendations waiting for a decision |
| POST | `/agent/grievances/{t}/decision` | `{approve, comment?, refund_amount?}`. 202. Records the decision and resumes the workflow in the background. `refund_amount` (greater than 0) is required when approving a refund proposal that has no amount, and is rejected for anything else |

Statuses of an execution: `running`, `awaiting_approval`, `completed`, `failed`.
Outcomes: `resolved`, `rejected`, `escalated`, `awaiting_customer`.

`ExecutionOut` fields: `id, ticket_id, status, current_node, outcome, created, classification, confidence, confidences, llm_calls, tokens_used, degraded[], error, steps, proposal, compliance, retrieval, escalation, reflection, started_at, completed_at`. `steps` is included only on the single-execution endpoint.

`degraded` tells you which fallbacks were used, for example `classification:rules`, `communication:template`, `reflection:skipped`.

Run and approve:
```bash
# run
curl -s -X POST localhost:8000/agent/grievances/CARE-20261127-K3F9QX/run \
  -H "Authorization: Bearer $STAFF_TOKEN" -H 'Idempotency-Key: demo-1'

# poll
curl -s localhost:8000/agent/grievances/CARE-20261127-K3F9QX/executions \
  -H "Authorization: Bearer $STAFF_TOKEN"

# approve
curl -s -X POST localhost:8000/agent/grievances/CARE-20261127-K3F9QX/decision \
  -H "Authorization: Bearer $STAFF_TOKEN" -H 'Content-Type: application/json' \
  -d '{"approve":true,"comment":"Matches policy"}'
```

Decision errors:
- 422 "Enter the refund amount to approve this refund" (approving an amount-less refund without `refund_amount`)
- 422 "refund_amount only applies when approving a refund"
- 403 "Refunds above 100 require admin approval" (support agent entered a larger amount)
- 422 "No AI workflow is awaiting approval for this grievance"
- 403 "...exceeds the refund limit and needs an admin" (support agent on a large refund)
- 409 "This approval was already decided"

A grievance already in `resolved`, `closed` or `rejected` cannot be run (422).

---

## 7. Documents (knowledge base)

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/documents` | A | multipart: `file`, `title`, `doc_type`, optional `allowed_roles` (comma-separated; default `support_agent,admin`) |
| GET | `/documents` | any | Non-admins see only active documents allowed for their role. Filters `doc_type`, `status_` (admin) |
| GET | `/documents/{id}` | any | One document if visible |
| POST | `/documents/search` | any | `{query (2-1000), top_k (1-10), doc_types?}`; role-filtered |
| POST | `/documents/{id}/reindex` | A | Re-extract and re-embed one document |
| POST | `/documents/rebuild-index` | A | Rebuild the whole FAISS index from stored chunks. Returns `{vectors}` |
| DELETE | `/documents/{id}` | A | Removes chunks, vectors, file and record |

Document types: `warranty_policy, refund_policy, replacement_policy, service_sop, product_manual, faq, escalation_policy, sla, other`.
File types: pdf, docx, txt, csv, xlsx.

Upload behaviour:
- Same title again creates version n+1 and archives the previous active version.
- Identical content for the same title returns 409.
- Failed indexing leaves the record with `status=failed` (use reindex to retry).

Search response:
```json
{
  "sufficient": true,
  "confidence": 0.62,
  "reason": "ok",
  "citations": [
    {"chunk_id":"...","document_id":"...","title":"Refund Policy","doc_type":"refund_policy",
     "version":1,"page":null,"score":0.62,"text":"Customers may request a full refund ..."}
  ]
}
```
When nothing passes the threshold: `sufficient=false`, `citations=[]`, a `reason` such as "no sufficiently relevant policy found" or "knowledge base is empty".

---

## 8. Admin and monitoring

| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/admin/analytics` | S, A | Totals, open count, by status/priority/category, escalated, average resolution hours, SLA met rate, overdue open, feedback average, AI executions by outcome, average LLM calls and tokens, degraded runs, injection flags, approval counts and rate, average decision hours |
| GET | `/admin/agent-performance` | A | Per node: runs, average and max ms, errors, error rate, LLM calls, tokens |
| GET | `/admin/audit-logs` | A | Filters: `resource_id`, `actor_id`, `action`, `outcome`, `skip`, `limit` |
| GET | `/admin/metrics` | A | Prometheus text format |

Audit actions you will see: `user.register`, `user.create_by_admin`, `user.role_change`, `user.activate`, `user.deactivate`, `user.password_change`, `auth.login`, `auth.refresh`, `auth.refresh_reuse_detected`, `auth.logout`, `auth.token_validation`, `authz.denied`, `grievance.create`, `grievance.status_change`, `grievance.assign`, `grievance.priority_change`, `grievance.message`, `grievance.ai_message`, `grievance.attachment_add`, `grievance.resolution_proposed`, `grievance.feedback`, `agent.workflow_start`, `agent.awaiting_approval`, `agent.approval_approved`, `agent.approval_rejected`, `agent.workflow_end`, `document.upload`, `document.delete`, `document.reindex`, `document.rebuild_index`.

Prometheus metric names: `care_http_requests_total`, `care_http_request_duration_seconds`, `care_auth_events_total`, `care_workflow_runs_total`, `care_workflow_active_seconds`, `care_node_duration_seconds`, `care_llm_calls_total`, `care_llm_tokens_total`, `care_tool_calls_total`, `care_guardrail_blocks_total`, `care_approvals_total`.

---

## 9. Agent tools (the internal "tool surface")

All agent tool calls go through `invoke_tool(agent, name, ctx, **kwargs)` in `backend/tools/registry.py`. It authorises against the allow-list, runs the tool with retry on database errors, records `{agent, tool, ok, duration_ms, error?}` into the step trace, and wraps failures in `ToolError`.

| Tool | Reads | Returns | Allowed for |
|---|---|---|---|
| `get_customer_profile(customer_id)` | `users` (name, email, created_at, is_active) | `{customer_id, email, is_active, account_age_days}` | investigation |
| `get_customer_history(customer_id, exclude_ticket?)` | `grievances` (last 10) | list of `{ticket_id, category, status, created_at, resolution_action}`; no free text | investigation, resolution |
| `search_policies(query, doc_types?)` | FAISS + `knowledge_chunks` | `{sufficient, confidence, reason, citations, context}` | knowledge, resolution, compliance |
| `recommend_escalation(reasons)` | nothing | `{escalate, reasons}`; records only, changes nothing | escalation |

Agents intake, classification and communication have no tools.

**Forbidden for every agent**, even if someone edits an allow-list by mistake: `approve_refund, execute_refund, issue_payment, delete_grievance, delete_user, change_role, change_permissions, update_user, send_email_unreviewed`.

A denied call raises `ToolDenied`, increments `care_guardrail_blocks_total{guard="tool"}`, and the node routes to escalation.

### Exposing the tools through MCP (optional future work)

Not implemented. If you want an MCP server, the clean approach:
1. Create an MCP server process (for example with the official Python `mcp` SDK) that imports `backend.tools.*` and registers the four read-only tools above.
2. Keep authorization in front: require a service token and reuse `authorize_tool` for the calling agent identity.
3. Do **not** expose any state-changing operation. Approval and execution must stay in FastAPI behind `require_role`.
4. Replace `_dispatch` in `registry.py` with an MCP client call, or leave it as is and use MCP only for external assistants.

---

## 10. Typical flows as API sequences

**Customer journey**
1. `POST /auth/register` then `POST /auth/login`
2. `POST /grievances`
3. `GET /grievances/{t}` and `GET /grievances/{t}/messages` (poll)
4. `POST /grievances/{t}/messages` to answer an information request
5. `POST /grievances/{t}/feedback` after resolution, or `POST /grievances/{t}/reopen`

**Support journey**
1. `GET /agent/approvals/pending`
2. `GET /agent/executions/{id}` to review steps, citations, compliance
3. `POST /agent/grievances/{t}/decision`
4. If escalated: `POST /grievances/{t}/messages` with an internal note, then `POST /grievances/{t}/resolution/manual`

**Admin setup**
1. `python -m scripts.create_admin`
2. `POST /users` for staff
3. `POST /documents` for each policy
4. `POST /documents/search` to verify retrieval
5. `POST /grievances/{t}/assign`

Next: `08_TESTING_OPERATIONS_TROUBLESHOOTING.md`.
