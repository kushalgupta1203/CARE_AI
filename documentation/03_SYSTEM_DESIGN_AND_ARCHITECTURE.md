# 03 - System Design and Architecture

The structure of CARE AI: layers, modules, data model, concurrency and consistency rules, security model, and how the design could grow.

---

## 1. Architecture at a glance

```
+---------------------------------------------------------------+
|  Streamlit frontend (frontend/)                               |
|  customer pages | staff pages | admin pages                   |
|  utils/api.py: HTTP client + token refresh. No other access.  |
+------------------------------+--------------------------------+
                               | HTTPS/JSON, Bearer JWT
+------------------------------v--------------------------------+
|  FastAPI backend (backend/)                                   |
|                                                               |
|  api/            thin routers, role guards, pydantic I/O      |
|  core/           config, security, dependencies, exceptions   |
|  services/       business rules (the real logic)              |
|  models/         pydantic schemas + state-machine tables      |
|                                                               |
|  workflows/      LangGraph graph, nodes, edges, checkpoints   |
|  agents/         9 agents, prompts, LLM factory, budget       |
|  tools/          guarded tool registry                        |
|  guardrails/     input, output, tool, policy                  |
|  rag/            ingestion, chunking, embeddings, FAISS, search|
|  observability/  logging, metrics, tracing                    |
|  database/       client, JSON-schema validators, indexes      |
+-------+-------------------+--------------------+--------------+
        |                   |                    |
   MongoDB             FAISS index file       Gemini API
   (11 collections     data/faiss_indexes/    (or Ollama)
   + checkpoints)
```

**Key rule** (from the scope document): FastAPI owns authentication, authorization and business rules. LangGraph only orchestrates AI reasoning and approved tool execution. The frontend never calls privileged AI tools directly.

It is a **modular monolith**: one deployable backend process, strong module boundaries, no microservices.

---

## 2. Layering and dependency direction

```
api  ->  services  ->  models, database, rag, workflows
workflows -> agents -> tools -> services/rag/database
agents, tools -> guardrails
everything -> core, observability
```

Rules the code follows:
- **Routers are thin.** They parse input, apply `require_role`, call a service function, and serialise output. Example: `grievance_routes.py`.
- **Services hold business logic.** They take the database handle and the acting user as arguments, which makes them easy to test without HTTP.
- **Agents never touch routers.** They get an `AgentContext` (database, LLM, settings, tool log).
- **Provider SDKs are imported only in `llm_factory.py`.** Everything else depends on the `StructuredLLM` protocol.
- **Domain exceptions** (`CareAIError` and subclasses) map to HTTP status codes in one place, the exception handler in `main.py`:

| Exception | HTTP |
|---|---|
| AuthenticationError | 401 (with `WWW-Authenticate: Bearer`) |
| AuthorizationError | 403 |
| NotFoundError | 404 |
| ConflictError | 409 |
| ValidationFailure | 422 |
| DatabaseError | 503 |
| other CareAIError | 500, message hidden |

---

## 3. Data model (MongoDB, database `care_ai`)

Every collection has a JSON Schema validator (`validationLevel=strict`, `validationAction=error`) as a second line of defence behind Pydantic. Extra fields are allowed so later features need no migration.

| Collection | Purpose | Key fields | Notable indexes |
|---|---|---|---|
| `users` | Accounts | email, password_hash (Argon2id), full_name, role, is_active, last_login_at | unique `email` |
| `refresh_tokens` | Session tokens (hash only) | user_id, token_hash, expires_at, revoked | unique `token_hash`; TTL on `expires_at` |
| `grievances` | Tickets | ticket_id, customer_id, assigned_to, category, subject, description, status, priority, severity, status_history[], proposed_resolution, actual_resolution, resolution_history[], reopen_count, sla_due_at, agent_workflow_active | unique `ticket_id`; customer+created; status+priority; assignee+status; sla_due |
| `grievance_messages` | Conversation and internal notes | grievance_id, sender_id, sender_role, message_type (`public`/`internal_note`), body | grievance+created_at |
| `grievance_attachments` | File metadata | grievance_id, filename, content_type, size, sha256, storage_path | grievance |
| `agent_executions` | One AI run | grievance_id, thread_id, idempotency_key, status, active, current_node, steps[], classification, confidences, llm_calls, tokens_used, degraded[], outcome, proposal, compliance, escalation, reflection, retrieval summary, error | unique `thread_id`; unique partial `idempotency_key`; **unique partial `grievance_id` where `active=true`** |
| `agent_approvals` | Human decision records | grievance_id, execution_id, proposed_action, requires_admin, decision, decided_by, decided_at, comment | execution; decision |
| `knowledge_documents` | Policy documents | title, doc_type, version, status, sha256, storage_path, allowed_roles, chunk_count | unique partial (`sha256`, `version`); title+version |
| `knowledge_chunks` | Text chunks and FAISS mapping | document_id, document_version, chunk_index, text, faiss_id, page, metadata | unique (`document_id`, `document_version`, `chunk_index`); unique `faiss_id` |
| `audit_logs` | Append-only audit trail | actor_id, actor_role, action, outcome, resource_type, resource_id, ip_address, details, created_at | created_at; actor; action; resource |
| `feedback` | Customer ratings | grievance_id, customer_id, rating, comment | unique `grievance_id` (one per ticket) |

LangGraph's `MongoDBSaver` adds `checkpoints` and `checkpoint_writes`. `agent_executions.thread_id` points to them, so grievance records never embed checkpoint data.

Design choices worth knowing:
- **Proposal and actual resolution are separate fields.** `proposed_resolution` is a recommendation; `actual_resolution` exists only after a human approves. Customers never see the proposal.
- **`status_history` is embedded** in the grievance (small, always read with it). Messages are separate because they grow without bound.
- **Execution snapshots** (`proposal`, `compliance`, `steps`) are copied onto `agent_executions` after each run so the UI can show a review without reading checkpoint internals.
- **Timestamps are timezone-aware UTC** (`tz_aware=True` on the client).

---

## 4. The workflow engine design

### 4.1 State
`GrievanceState` (`workflows/state.py`) is a `TypedDict`. All values must be BSON-serialisable because LangGraph checkpoints them. The only reducer is `trace` (list concatenation), so each node appends its own step log. The budget is a plain dict inside the state, which makes it survive checkpoint and resume.

Dependencies that must not be checkpointed (database handle, LLM client, settings) are passed through `AgentContext`, built fresh per node.

### 4.2 The node wrapper (`_wrap`)
Every node except `await_approval` runs through one wrapper that:
1. builds the budget from state and enforces it (`budget.step`)
2. runs the node function
3. converts exceptions into `state["error"]` instead of raising:
   - `BudgetExceeded` becomes `budget_exceeded:<limit>`
   - `ToolDenied` / `ValidationFailure` become `<node>:<ExceptionName>`
   - any other exception becomes `<node>:<ExceptionName>` and is logged
4. adds elapsed time to the budget
5. appends a trace entry: node, timestamp, duration, LLM calls, tokens, tool calls, brief output

Edges then route on `state["error"]` to `escalate`. One mechanism handles every failure.

### 4.3 Human-in-the-loop
`await_approval` calls `interrupt(...)` and does nothing else. LangGraph re-executes the interrupted node from its start on resume, so side effects there would run twice. All side effects live in `request_approval` (before the pause) and `execute`/`reject` (after).

The run/resume cycle (`agent_service.py`):
- `run_workflow` -> `graph.invoke(initial_state)` -> returns at the interrupt -> `_finalize` sees `snap.next` is set and stores `status=awaiting_approval`.
- `record_decision` validates and records the decision in the database.
- `resume_workflow` -> `graph.invoke(Command(resume=payload))` -> continues -> `_finalize` stores `completed`.

### 4.4 Idempotency
| Risk | Defence |
|---|---|
| Double-click on "run AI" | Partial unique index: one active execution per grievance. Second call returns the existing one. |
| Client retry with the same request | `Idempotency-Key` header, unique partial index on `idempotency_key`. |
| Double approval | `find_one_and_update` on `decision: pending`. Loser gets 409. |
| Resume replays `execute` | `execute` checks whether the ticket is already resolved by that approver and skips. |
| Duplicate customer message | `message_posted` flag in state. |
| Duplicate approval row | `request_approval` checks for an existing pending row for the execution. |
| Race on status change | Update filter includes the current status; mismatch raises 409. |

### 4.5 Failure containment
- LLM failure after retries: `LLMUnavailable`, each agent has a deterministic fallback and records it in `degraded` (for example `classification:rules`).
- Tool failure: retried on `PyMongoError` once, then `ToolError`; the agent degrades or the flow escalates.
- A crash outside the graph: `_fail` marks the execution `failed`, clears the `active` flag, and writes an audit entry, so the ticket is not blocked forever.
- Missing LLM key: `ConfigurationError` becomes `LLMUnavailable`; the system runs rule-only.

---

## 5. The LLM layer design (`agents/llm_factory.py`)

- `StructuredLLM` protocol: `structured(schema, system, user, budget, agent) -> schema instance`. Tests substitute a scripted fake.
- `LLMClient` wraps a LangChain chat model with `with_structured_output(schema, include_raw=True)`.
- Retries via `tenacity`: up to `LLM_MAX_RETRIES` (3), exponential wait capped at 8 s. Retries on timeouts, rate limits, 5xx and unparseable output. **Not** on `NotFound`, `PermissionDenied`, `Unauthenticated`, `InvalidArgument`, `BadRequest`, or configuration errors (they would fail again).
- Each attempt, including retries, spends from the budget. The underlying SDK retry is disabled (`max_retries=0`) so the project's budget sees every call.
- If the provider returns text instead of structured output, `json_repair` tries to fix it before validation.
- Provider choice by `LLM_PROVIDER`: `gemini` (default, model `gemini-3.1-flash-lite`) or `ollama` (default `qwen2.5`, needs `langchain-ollama`).

---

## 6. Security model

| Concern | Mechanism | Code |
|---|---|---|
| Password storage | Argon2id via `pwdlib` | `core/security.py` |
| Login enumeration | Same error text; dummy-hash verification when the user is missing | `verify_password` |
| Access tokens | JWT HS256, 30 min, claims `sub, role, type, iss, jti, iat, exp`; issuer and type verified | `create_access_token` |
| Role changes | Role read from DB per request, not from the token | `get_current_user` |
| Refresh tokens | Random 48-byte value, SHA-256 hash stored, rotated on use, reuse revokes all sessions, TTL cleanup | `auth_service.refresh` |
| Authorization | `require_role(...)` dependency; denials audited | `core/dependencies.py` |
| Object-level access | Customers get 404 (not 403) for others' tickets so ticket ids do not leak | `get_by_ticket` |
| Internal data hiding | Customers never receive internal notes, severity, status reasons, or unapproved proposals | `list_messages`, `grievance_to_out` |
| Uploads | Allow-listed extensions, size cap, magic-byte check, safe filename, random storage name, `nosniff` download header | `validate_upload` |
| Prompt injection | Input normalisation, patterns, isolation tags, no raw text to LLM when flagged | `input_guard.py` |
| Over-powered agents | Tool allow-lists, forbidden list, human approval gate | `tool_guard.py` |
| Refund limit | Above `REFUND_AUTO_LIMIT`, only admin can approve (checked at decision and again at execution) | `assess_refund`, `_check_refund_limit` |
| Secrets in logs | `SecretStr`, structlog redaction processor, LangSmith payload redaction | `config.py`, `logging.py`, `tracing.py` |
| Metrics exposure | `/admin/metrics` is admin-only | `admin_routes.py` |
| Self-lockout | Admins cannot change their own role or deactivate themselves | `auth_service.set_role` |

Known gaps (not implemented): rate limiting on login, CORS configuration (only needed if a browser frontend calls the API directly), HTTPS termination, secret rotation, PII detection beyond regex redaction in traces.

---

## 7. Concurrency and consistency

- **Standalone MongoDB has no multi-document transactions.** The design avoids needing them: single-document atomic updates, filters on current state, unique indexes as locks, and idempotent steps.
- **Background work** uses FastAPI `BackgroundTasks`. The workflow runs in the same process after the HTTP response is sent. If the server restarts mid-run, the execution stays `running` and the ticket stays blocked (the `active` flag). There is no recovery job (see section 9).
- **FAISS** is accessed under an `RLock`; writes persist atomically (temp file then `os.replace`). It is a single-process store. Running several uvicorn workers would give each its own in-memory copy, so index changes made by one worker are invisible to the others until restart. Keep one worker.
- **Synchronous routes.** Handlers are plain `def`, so FastAPI runs them in a thread pool. The LLM calls block a worker thread for seconds, which is why they run as background tasks.

---

## 8. Observability design

Three signals, all optional beyond logs:

1. **Logs** (`structlog`): console in development, JSON when `LOG_JSON=true`. Request id bound through `contextvars`. One access log line per request without bodies or headers.
2. **Metrics** (`prometheus_client`, private registry): HTTP requests and latency by route template (low cardinality), auth events, workflow runs and duration, node duration, LLM calls and tokens, tool calls, guardrail blocks, approvals.
3. **Traces**: per-execution `steps` stored in MongoDB (always on); LangSmith callback (opt-in, redacted); OpenTelemetry for FastAPI (opt-in with `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`).

Plus the **audit log**, which is a business record rather than a debugging aid: who did what to which resource with which outcome. Audit writes never raise. A failed audit write is logged and the request continues.

---

## 9. Scaling and evolution

Current limits and the natural next steps:

| Limit today | Consequence | Next step |
|---|---|---|
| Workflow runs in the API process | A restart can leave a run stuck as `running` | Job queue (Celery/RQ/Arq) plus a reaper that fails stale executions |
| FAISS flat index, single process | Exact search, fine up to hundreds of thousands of chunks; not shareable across workers | Move to a vector database (pgvector, Qdrant) or FAISS behind its own service |
| Vector search only | Misses exact keywords (product codes) | Hybrid BM25 plus vector, reranker |
| No order data | Refund amounts cannot be validated | Order service or table; pass amount into the proposal |
| Streamlit session state holds tokens | Reloading the tab logs out | Cookie-based session component or a separate frontend |
| SLA is computed, never enforced | Overdue tickets are only visible in analytics | Scheduled SLA job that escalates |
| No rate limiting | Login brute force relies on Argon2 cost only | Per-IP and per-account limits |
| MongoDB standalone | No transactions | Replica set; the code already works either way |

---

## 10. Design decisions in one table

| Decision | Reason |
|---|---|
| Modular monolith | One team, one deploy, easy debugging; modules still have clean seams |
| Human approval for every resolution | Legal and financial risk of autonomous refunds; builds trust |
| Hybrid agents (rules plus LLM) | Rules are cheap, fast, testable; the LLM is used where language understanding is needed |
| Structured output with Pydantic | Typed, validated results instead of parsing free text |
| FAISS plus MongoDB split | Vectors in the index, everything else queryable in the database |
| Escalate on any failure | A person can always handle what the system cannot |
| Per-node trace stored in MongoDB | The UI and analytics can answer "what happened" without a tracing vendor |
| Pluggable LLM and embedder | Testing with fakes, switching providers with one variable |

Next: `04_TECH_STACK_DEEP_DIVE.md`.
