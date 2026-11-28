# 02 - Tutorial: How CARE AI Works

A guided tour of the system from several viewpoints: the customer, the support agent, the admin, the AI workflow, the data, and the safety rules. Each section points to the code that implements it.

---

## 1. The idea in one paragraph

A customer submits a complaint. A team of AI agents reads it, classifies it, looks at the customer's history, searches the company's policy documents, and writes a recommended resolution with citations. Rule-based checks and a second AI review test that recommendation. The workflow then stops and waits. Only an authenticated support agent or admin can approve it. Nothing happens to the customer's case until a person says yes. Every step is logged and can be inspected later.

Three principles sit behind everything:

1. **Agents recommend, humans decide.** There is no tool that executes a refund. See `backend/guardrails/tool_guard.py`.
2. **Rules beat the LLM.** Deterministic checks have the final say on compliance (`policy_validator.py`). The LLM can only add concerns.
3. **Failure goes to a human.** Any error, timeout or budget overrun routes to the `escalate` node instead of crashing.

---

## 2. The three users

### Customer
- Registers himself or herself in the UI (always gets the role `customer`).
- Submits a grievance: category, subject (3 to 200 chars), description (10 to 10000 chars), optional order reference, optional attachments (png, jpg, jpeg, pdf, txt, max 10 MB).
- Sees only public messages and the status. Never sees internal notes, severity, or the AI's unapproved proposal (`grievance_to_out(for_customer=True)`).
- Can reply, add attachments, give feedback (1 to 5, once, only after resolution), and reopen (resolved, closed or rejected tickets, at most 3 times).

### Support agent
- Sees all tickets, can filter, add internal notes, change status and priority, escalate, run the AI workflow, approve or reject AI recommendations, view documents and analytics.
- Cannot assign tickets, manage users or documents, or read the audit log.
- Cannot approve a refund above `REFUND_AUTO_LIMIT` (default 100). That needs an admin.

### Admin
- Everything a support agent can do, plus: assign tickets to support agents, upload/delete/re-index documents, create users and change their roles, read the audit log, see per-node agent performance and Prometheus metrics.

Roles are checked in `require_role(...)` (`backend/core/dependencies.py`). The role is read from the database on every request, not trusted from the token, so a role change or deactivation applies immediately.

---

## 3. A ticket's life (status machine)

Statuses: `submitted`, `under_review`, `awaiting_customer`, `pending_approval`, `escalated`, `resolved`, `closed`, `reopened`, `rejected`.

Allowed moves (`TRANSITIONS` in `backend/models/grievance.py`):

```
submitted         -> under_review, escalated, rejected
under_review      -> awaiting_customer, pending_approval, escalated, resolved, rejected
awaiting_customer -> under_review, escalated, closed
pending_approval  -> under_review, resolved, escalated, rejected
escalated         -> under_review, resolved, rejected
resolved          -> closed, reopened
closed            -> reopened
reopened          -> under_review, escalated
rejected          -> reopened, closed
```

Two rules that surprise people:
- Staff cannot set `resolved` through the plain status endpoint. Resolution has to go through the resolution endpoints so the outcome is recorded.
- Only a customer can set `reopened`.

Every change is an atomic `find_one_and_update` filtered on the current status. If two requests race, the second fails with 409 instead of double-applying. Each change appends to `status_history` and writes an audit entry.

SLA due dates are computed from priority: critical 4 h, high 24 h, medium 72 h, low 120 h. Changing the priority recomputes the due date from the original creation time.

---

## 4. The AI workflow, step by step

The graph is built in `backend/workflows/grievance_graph.py`. Node bodies are in `backend/workflows/nodes.py`, agents in `backend/agents/`, routing in `backend/workflows/edges.py`.

```
START
  |
intake ----(flagged or error)-----------------------------> escalate
  |  \---(incomplete)--> ask_info --> notify_info --> END
  v
classification --(error, low confidence, critical, ...)---> escalate
  v
investigation
  v
knowledge  (RAG)
  v
resolution --(no proposal, or action = escalate)----------> escalate
  v
reflection
  v
compliance --(failed)-------------------------------------> escalate
  v
request_approval
  v
await_approval   <== PAUSE: human interrupt, state saved in MongoDB
  |-- approved --> execute --> notify_resolved --> END
  |-- rejected --> reject  --> notify_rejected --> END
  '-- other    --> escalate --> notify_escalated --> END
```

Any node that sets `state["error"]` sends the flow to `escalate`.

### 4.1 Intake (`intake_agent.py`) - hybrid
1. Normalises the text (Unicode NFKC, strips zero-width and control characters) and runs the prompt-injection patterns. If anything matches, the case is flagged, the raw text never reaches the LLM, and the flow goes to `escalate`.
2. **High-risk pre-check** (`detect_high_risk` in `input_guard.py`): deterministic patterns for `safety` (overheating, fire, smoke, burns, injury), `legal` (lawyer, lawsuit), `fraud` and `manager_request`. A match sets `risk_flags`, skips the LLM and routes straight to `escalate`. This runs before the completeness check, so these complaints no longer wait for the customer.
3. Rule checks: fewer than 5 words in the description, or no order reference when the category is refund, delivery, product_defect, warranty or billing, add to a "missing information" list.
4. The LLM (`IntakeResult`) judges completeness and writes a neutral summary. The customer text is wrapped in `<customer_text>` tags with a notice that it is untrusted data.
5. Incomplete means `ask_info`: status becomes `awaiting_customer`, and the customer gets a message listing what is missing.

### 4.2 Classification (`classification_agent.py`) - LLM
Returns category, severity (minor to critical), priority (low to critical), confidence (0 to 1) and short reasoning. If the LLM is unavailable, falls back to the customer's category with confidence 0.3.

Right after it, `after_classification` calls `escalation_reasons(state)`. Any reason sends the case to a human immediately:
- classification confidence below 0.5
- severity or priority is critical
- 3 or more earlier grievances in the same category (needs investigation data, so mostly relevant on later checks)
- reopened 2 or more times
- input was flagged
- earlier error

### 4.3 Investigation (`investigation_agent.py`) - deterministic
Calls two read-only tools: `get_customer_profile` (account age) and `get_customer_history` (last 10 tickets, summaries only). Computes repeat count in the same category, open cases, previous refunds, and writes notes such as "2 earlier grievances in the same category". If the tools fail, it records `degraded` and continues.

### 4.4 Knowledge (`knowledge_agent.py`) - deterministic RAG
Builds a query from category, subject and the intake summary, then calls `search_policies`. The result says whether the evidence is `sufficient`, gives a confidence (the best cosine score), the citations, and a numbered context text for prompting. See section 6.

### 4.5 Resolution (`resolution_agent.py`) - LLM
- If retrieval was not sufficient, the agent does not ask the LLM at all. It produces a fixed proposal: action `escalate`, confidence 0.2. This stops the model from inventing policy.
- Otherwise the LLM sees the case brief plus the numbered policy excerpts and returns one `ResolutionProposal`: action (refund, replacement, repair, credit, apology, information, escalate), summary, optional refund amount, confidence, policy basis.
- Citations are copied from the retrieval result, never from the LLM output, so sources cannot be fabricated.

### 4.6 Reflection (`resolution_agent.py: reflection_agent`) - LLM
The agent critiques its own proposal against the policies. If it is not acceptable and a revised proposal is offered, the revised one replaces it. If reflection fails, it is skipped and recorded.

### 4.7 Compliance (`compliance_agent.py`) - deterministic first, LLM second
`validate_resolution` checks:
- action is one of the known actions
- a refund proposal may have no amount (the system holds no order values, so the model cannot know it). That case is marked "needs human review" and passes; the **approver must enter the amount** when approving. A non-refund must not carry an amount
- a refund with an amount above `REFUND_AUTO_LIMIT` sets `requires_admin`
- refund, replacement, repair and credit need retrieved policy support and citations
- confidence is at least 0.5
- summary is not empty

If those pass, an LLM compliance reviewer runs. It can add concerns and fail the check, but it can never rescue a failed deterministic check. A failed check means escalation.

### 4.8 request_approval and await_approval
`request_approval` stores the proposal on the grievance (`proposed_resolution`), moves status to `pending_approval`, marks `agent_workflow_active`, and creates an `agent_approvals` row with decision `pending`. Only the proposal is stored. Nothing is executed.

`await_approval` is a bare LangGraph `interrupt()`. The graph state is checkpointed in MongoDB (`checkpoints`, `checkpoint_writes`). The workflow can wait days. Only active compute time counts toward the time limit.

### 4.9 Human decision
`POST /agent/grievances/{ticket}/decision` with `{"approve": true|false, "comment": "...", "refund_amount": 80}`. `refund_amount` is required when approving a refund the AI left without an amount, and is rejected (422) in any other case. `record_decision` in `agent_service.py`:
1. Checks the caller is staff.
2. Finds the execution in `awaiting_approval` and its pending approval row.
3. If the proposal needs an admin and the caller is not one, 403. If the amount the approver entered is above `REFUND_AUTO_LIMIT` and the caller is not an admin, 403 as well.
4. Claims the approval atomically (`pending` to `approved|rejected`). A double click returns 409.
5. Returns a payload that resumes the graph in a background task.

The payload contains the approver's id and role. `execute` and `reject` then re-check the approver in the database (active user, same role) instead of trusting the payload.

### 4.10 execute / reject
- `execute` calls `decide_resolution`, which writes `actual_resolution` and moves the grievance to `resolved`. No payment system exists, so "executing a refund" only records the approved resolution. It is idempotent: a retry does not record it twice.
- `reject` moves the grievance back to `under_review` and keeps the rejected proposal in `resolution_history`.

### 4.11 notify_*
The communication agent drafts a customer message. The LLM never sees the raw customer text, only ticket id, outcome type and the amounts it may mention. The draft passes the output guard (section 7). After two failed drafts, or when anything is flagged or broken, a fixed template is used. The message is posted exactly once (`message_posted` flag).

### 4.12 escalate
`escalation_agent` collects reasons (flagged input, low confidence, critical severity, no proposal, failed compliance, an error), calls the `recommend_escalation` tool, moves the grievance to `escalated` and records the reasons in the status history. The customer receives an "a senior team member will review" message.

---

## 5. Execution limits (budget)

`ExecutionBudget` (`backend/agents/budget.py`) travels inside the workflow state:

| Limit | Default | Setting |
|---|---|---|
| Steps (nodes) | 15 | `MAX_AGENT_ITERATIONS` |
| LLM calls | 20 | `MAX_LLM_CALLS_PER_WORKFLOW` |
| Tokens | 50000 | `TOKEN_BUDGET` |
| Active seconds | 120 | `WORKFLOW_TIMEOUT_SECONDS` |

Retries consume budget too. When a limit is hit, the node sets `error = "budget_exceeded:<limit>"` and the flow escalates. The escalate and notify nodes are exempt from the step limit so a failed run still ends with a person and a customer message.

Why it matters: a looping or expensive run cannot burn money silently.

---

## 6. The RAG pipeline (documents to evidence)

### Upload (admin) - `document_service.upload_document`
1. Validate extension (pdf, docx, txt, csv, xlsx), size, and file signature (a `.pdf` must start with `%PDF-`, `.docx` and `.xlsx` with the zip header).
2. Compute SHA-256. If the same title already has an active version with the same hash, reject with 409.
3. Version = latest version of that title + 1.
4. Save the file under `data/documents/<id>/v<version>.<ext>`.
5. Extract text (`rag/ingestion.py`): PDF per page, DOCX paragraphs and tables, TXT, CSV and XLSX as "column: value" lines.
6. Chunk (`rag/chunking.py`): about 800 characters, 120 overlap, never across pages, split at paragraph or sentence boundaries.
7. Embed with MiniLM (384 dimensions, normalised) in batches of 64.
8. Insert chunk records into MongoDB with a random 63-bit `faiss_id`, then add the vectors to FAISS (`IndexIDMap2(IndexFlatIP)`, so inner product equals cosine).
9. Mark the document `active` and archive older versions of the same title (their chunks leave the index).

### Retrieval - `rag/retrieval.py`
1. Embed the query.
2. If the index is empty, return "knowledge base is empty".
3. Search FAISS for `max(top_k*5, 20)` neighbours, look up their chunks in MongoDB with metadata filters (role access, document type), keep scores at or above `RAG_MIN_SCORE` (0.40). If too few survive, widen the search.
4. Return up to `RAG_TOP_K` (4) citations: title, type, version, page, score, text.
5. If nothing passes the threshold, `sufficient=False` with a reason. Callers must not guess.

Agents call retrieval as a trusted internal caller (`role=None`). The `/documents/search` endpoint applies the caller's role to filter documents.

Why FAISS plus MongoDB: FAISS only stores vectors and integer ids. Text, metadata, versions and access rules live in MongoDB, joined by `faiss_id`. If the index file is lost, `rebuild-index` re-embeds all chunk texts.

---

## 7. Guardrails (six layers)

| Layer | Where | What it stops |
|---|---|---|
| Input | `guardrails/input_guard.py` | Prompt injection: "ignore previous instructions", "reveal your system prompt", role overrides, jailbreak words, chat-template tokens, "bypass approval", "approve refund immediately". Text is normalised first to defeat look-alike and invisible-character tricks. |
| Prompt isolation | `wrap_untrusted` and `UNTRUSTED_NOTICE` | Customer text sits inside `<customer_text>` tags; look-alike closing tags inside the text are removed. |
| Tool | `guardrails/tool_guard.py` | Each agent has an allow-list of tools. A forbidden list (approve_refund, execute_refund, issue_payment, delete_user, change_role, ...) is denied for everyone. `require_human_approval` blocks any state change without an authenticated staff approval. |
| Output | `guardrails/output_guard.py` | Customer messages: no prompt leakage (canary string), no abusive words, no guarantees or promises, money amounts must equal the approved amount, no unexpected email addresses, no invented timeframes. |
| Policy | `guardrails/policy_validator.py` | Deterministic rules on the proposal (section 4.7). |

A flagged grievance is still stored and still gets a human. The customer has a real problem even if the text looks like an attack.

---

## 8. Observability: what you can look at

| Question | Where to look |
|---|---|
| What did the AI do for this ticket? | `GET /agent/executions/{id}` returns `steps`: per node duration, LLM calls, tokens, tools used, brief output |
| Why did it escalate? | execution `escalation.reasons`, and the status history reason "AI workflow: ..." |
| Who approved what? | `agent_approvals` and the audit log (`agent.approval_approved`) |
| How slow or error-prone is each node? | `GET /admin/agent-performance` |
| Business numbers | `GET /admin/analytics` |
| Security events | `GET /admin/audit-logs?action=auth.login&outcome=failure` |
| Prometheus | `GET /admin/metrics` (admin only) |
| LangSmith | set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY`; inputs and outputs are redacted first |
| Logs | structlog console or JSON (`LOG_JSON=true`); passwords, tokens and keys are masked; every request has an `X-Request-ID` |

---

## 9. Authentication flow

1. `POST /auth/login` returns an access token (JWT, 30 minutes) and a refresh token (opaque random string, 7 days). Only the SHA-256 hash of the refresh token is stored.
2. Use `Authorization: Bearer <access_token>`.
3. `POST /auth/refresh` swaps a refresh token for a new pair and revokes the old one. If an already-used refresh token shows up again, all of that user's sessions are revoked (reuse detection).
4. Unknown user and wrong password return the same message, and the code hashes against a dummy value so timing does not reveal which emails exist.
5. Changing a password, changing a role, or deactivating a user revokes all refresh tokens.

---

## 10. Worked example

Customer writes: "Phone stopped charging after two weeks. I have the order number and would like a refund." Category `product_defect`, order `ORD-1001`.

1. Ticket `CARE-20261127-K3F9QX` created, status `submitted`, priority `medium`, SLA 72 h.
2. Background task starts the workflow, status becomes `under_review`.
3. Intake: no injection, 17 words, order reference present, LLM says complete.
4. Classification: `product_defect`, severity `moderate`, confidence 0.9. No escalation reason.
5. Investigation: new customer, no history.
6. Knowledge: finds "Refund Policy" and "Warranty Policy" chunks, best score maybe 0.6, sufficient.
7. Resolution: proposes `refund`. No order amount exists in the system, so the amount is left empty (`None`).
8. Compliance: deterministic rules pass (policy cited, confidence fine); the empty amount only marks "needs human review". The LLM compliance review runs.
9. The proposal waits in AI approvals. The approver types the refund amount (for example 80), clicks Approve, and the ticket becomes `resolved`. If the amount is above 100, only an admin can approve.

---

## 11. Common questions

**Why did my ticket go to `awaiting_customer`?** Intake judged it incomplete (fewer than 5 words, missing order reference for that category, or the LLM said so). Safety, legal, fraud and manager-request text is caught earlier by the high-risk pre-check and escalates instead.

**Why `escalated` and not `pending_approval`?** One of: low confidence, critical severity, no policy found, failed compliance, injection suspected, an error or budget limit.

**Does the customer's reply restart the AI?** No. The status returns to `under_review`, but staff must run the workflow again (`POST /agent/grievances/{ticket}/run`).

**Can the AI refund money?** No. There is no payment system. Approval records the resolution on the ticket.

**Can two workflows run on one ticket?** No. A unique partial index (`uq_active_per_grievance`) allows only one active execution per grievance. A repeated run call returns the existing execution.

Next: `03_SYSTEM_DESIGN_AND_ARCHITECTURE.md`.
