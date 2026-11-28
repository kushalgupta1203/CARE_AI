# 11 - Code Map

A file-by-file guide, plus "where do I change X" recipes and a recommended reading order.

---

## 1. Recommended reading order (about 3 hours)

1. `backend/main.py` - app wiring, middleware, error mapping
2. `backend/core/config.py`, `dependencies.py` - settings and guards
3. `backend/models/grievance.py` - state machine and schemas
4. `backend/services/grievance_service.py` - ticket logic
5. `backend/workflows/state.py`, `edges.py`, `grievance_graph.py` - the graph shape
6. `backend/workflows/nodes.py` - how nodes run
7. `backend/agents/*.py` - one by one, in graph order
8. `backend/services/agent_service.py` - run, pause, resume
9. `backend/guardrails/*.py`
10. `backend/rag/*.py` and `services/document_service.py`
11. `tests/integration/test_workflow.py` - the system in action
12. `tests/agent_evaluation/harness.py`

---

## 2. Backend

### `backend/main.py`
FastAPI app. `lifespan` pings MongoDB and runs `initialise_database`. Includes six routers. `care_error_handler` maps `CareAIError` subclasses to HTTP codes. `observe_requests` middleware: request id, access log, Prometheus metrics. `/health`.

### `backend/core/`
| File | Contents |
|---|---|
| `config.py` | `Settings` (pydantic-settings), `get_settings()` cached. Validates Mongo URI and log level |
| `security.py` | Argon2 hashing, dummy-hash verification, JWT create/decode, refresh token generate/hash |
| `dependencies.py` | `get_db`, `get_current_user` (reads role from DB), `require_role(...)`, `client_ip` |
| `exceptions.py` | `CareAIError` and 6 subclasses |

### `backend/api/` (thin routers)
| File | Prefix | Notes |
|---|---|---|
| `auth_routes.py` | `/auth` | register, login, refresh, logout |
| `user_routes.py` | `/users` | profile, password, admin management |
| `grievance_routes.py` | `/grievances`, `/customers` | ticket CRUD, messages, attachments, staff and customer actions; auto-starts the workflow on submit |
| `agent_routes.py` | `/agent` | run, executions, pending approvals, decision; `ExecutionOut` model |
| `document_routes.py` | `/documents` | upload, list, search, reindex, rebuild, delete |
| `admin_routes.py` | `/admin` | analytics, agent performance, audit logs, metrics |

### `backend/services/` (business logic)
| File | Key functions |
|---|---|
| `auth_service.py` | `register_customer`, `create_user_as_admin`, `login`, `refresh` (atomic claim and reuse detection), `logout`, `change_password`, `set_role`, `set_active` |
| `grievance_service.py` | `create_grievance`, `_transition` (atomic status change), `assign`, `change_priority`, `escalate`, `reopen`, `add_message`, `timeline`, `propose_resolution`, `decide_resolution`, `resolve_manually`, `submit_feedback`, `validate_upload`, `add_attachment`, system helpers used by the workflow (`system_transition`, `add_system_message`, `set_workflow_active`) |
| `agent_service.py` | `start_workflow` (idempotent), `run_workflow`, `resume_workflow`, `_finalize` (stores trace, detects pause), `_fail`, `record_decision` (atomic claim), queries |
| `document_service.py` | `upload_document` (versioning), `_index_document`, `delete_document`, `reindex_document`, `rebuild_index`, `list_documents`, `can_view` |
| `analytics_service.py` | `summary`, `agent_performance`, `audit_logs` |
| `audit_service.py` | `log_event` (never raises) |

### `backend/models/`
| File | Contents |
|---|---|
| `user.py` | `Role`, request and response models, password strength validator, `user_to_public` |
| `grievance.py` | `Status`, `Priority`, `Severity`, `TRANSITIONS`, `SLA_HOURS`, `MAX_REOPENS`, `CATEGORIES`, request and response models, `grievance_to_out(for_customer=...)` |
| `document.py` | `DocType`, `DocumentOut`, `SearchRequest/Response` |

### `backend/agents/`
| File | Role | LLM? |
|---|---|---|
| `intake_agent.py` | Injection check, completeness, summary | yes (after rules) |
| `classification_agent.py` | Category, severity, priority, confidence | yes, rule fallback |
| `investigation_agent.py` | Customer profile and history through tools | no |
| `knowledge_agent.py` | Policy retrieval through tool | no |
| `resolution_agent.py` | `resolution_agent` and `reflection_agent` | yes |
| `compliance_agent.py` | Rules first, LLM review second | both |
| `communication_agent.py` | Guarded customer message, template fallback | yes |
| `escalation_agent.py` | `escalation_reasons` (pure) and the agent | no |
| `llm_factory.py` | `LLMClient`, `build_chat_model`, `get_llm_client`, `set_llm_client` | - |
| `schemas.py` | Structured outputs: `IntakeResult`, `ClassificationResult`, `ResolutionProposal`, `Reflection`, `ComplianceReview`, `CustomerMessage` | - |
| `prompts.py` | System prompts, each with the canary and the untrusted-text notice | - |
| `budget.py` | `ExecutionBudget`, `BudgetExceeded` | - |
| `context.py` | `AgentContext` (db, llm, settings, tool_log) | - |

### `backend/workflows/`
| File | Contents |
|---|---|
| `state.py` | `GrievanceState` TypedDict |
| `edges.py` | `after_intake`, `after_classification`, `after_resolution`, `after_compliance`, `after_approval`, `or_escalate` |
| `grievance_graph.py` | `build_graph`, `initial_state` |
| `nodes.py` | `_wrap`, `build_nodes`, side-effect nodes (`_request_approval`, `_execute`, `_reject`, `_escalate`, `_ask_info`, `_notify`), `_await_approval` (interrupt), `NullLLM` |
| `checkpoints.py` | `get_checkpointer` (MongoDBSaver) |

### `backend/tools/`
`registry.py` (`invoke_tool`, `ToolError`), `customer_tools.py`, `policy_tools.py`, `escalation_tools.py`.

### `backend/guardrails/`
`input_guard.py` (`check_input`, `wrap_untrusted`), `output_guard.py` (`check_customer_message`, `PROMPT_CANARY`), `tool_guard.py` (`TOOL_ALLOWLIST`, `FORBIDDEN_TOOLS`, `authorize_tool`, `assess_refund`, `require_human_approval`), `policy_validator.py` (`validate_resolution`).

### `backend/rag/`
`ingestion.py` (extract and signature check), `chunking.py`, `embeddings.py` (`SentenceTransformerEmbedder`, `HashEmbedder`, `set_embedder`), `vector_store.py` (`FaissStore`, `get_store`), `retrieval.py` (`retrieve`, `Citation`, `RetrievalResult`).

### `backend/observability/`
`logging.py` (structlog and redaction), `metrics.py` (Prometheus registry), `tracing.py` (redaction, LangSmith callbacks, `run_config`, OpenTelemetry).

### `backend/database/`
`mongodb.py` (client, ping, transaction check), `schema.py` (validators), `indexes.py`, `setup.py` (`initialise_database`).

---

## 3. Frontend

| File | Contents |
|---|---|
| `frontend/app.py` | Page config, login/register, role-based navigation |
| `frontend/utils/api.py` | HTTP client, token refresh, `ApiError`, session helpers |
| `frontend/utils/ui.py` | Status icons, categories, `safe()`, message rendering |
| `frontend/views/customer.py` | `submit_page`, `tickets_page`, ticket detail, feedback and reopen |
| `frontend/views/staff.py` | `queue_page`, ticket detail with AI review, conversation, actions and history tabs, `approvals_page`, `documents_page`, `analytics_page`, `audit_page` |

## 4. Scripts

`scripts/init_db.py` (provision database, `--drop`), `scripts/create_admin.py` (first admin with hidden password prompt).

---

## 5. Recipes: "where do I change X?"

| Goal | Touch |
|---|---|
| Add a grievance category | `models/grievance.py` `CATEGORIES`, `agents/schemas.py` `Category`, `frontend/utils/ui.py` `CATEGORIES`, optionally `intake_agent._ORDER_REF_CATEGORIES` |
| Add a status | `models/grievance.py` `Status` and `TRANSITIONS`, `database/schema.py` `GRIEVANCE_STATUSES`, `frontend/utils/ui.py` icons |
| Add a field to grievances | `GrievanceCreate` and `GrievanceOut`, `create_grievance`, `grievance_to_out`, validator in `schema.py` (if required), frontend form |
| Change the refund limit | `.env` `REFUND_AUTO_LIMIT` |
| Add a resolution action | `agents/schemas.py` `ActionLabel`, `guardrails/policy_validator.py` `RESOLUTION_ACTIONS` and `EVIDENCE_REQUIRED`, `prompts.RESOLUTION` |
| Add a new agent tool | function in `tools/`, branch in `registry._dispatch`, name in `tool_guard.TOOL_ALLOWLIST` for the right agents, test |
| Add a new agent node | agent file, node in `nodes.build_nodes`, edge in `grievance_graph.build_graph`, routing function in `edges.py`, test in `test_workflow.py` |
| Add a safety pre-check | `intake_agent.py` before the LLM call, set a flag in state, route in `edges.after_intake`, add a case to `dataset.json` |
| Add a prompt-injection pattern | `input_guard._INJECTION_PATTERNS`, test in `test_guardrails.py` |
| Change chunking | `.env` `CHUNK_SIZE`/`CHUNK_OVERLAP`, then `POST /documents/{id}/reindex` per document |
| Change retrieval strictness | `.env` `RAG_MIN_SCORE`, `RAG_TOP_K`; re-run evaluation |
| Use another LLM provider | `agents/llm_factory.py` `build_chat_model`, `DEFAULT_MODELS`, `Settings.llm_provider` literal |
| Add an endpoint | service function, router function with `require_role`, Pydantic models, test in `tests/integration` |
| Add an audit event | call `log_event(...)` in the service; keep secrets out of `details` |
| Add a metric | `observability/metrics.py`, increment where the event occurs |
| Add an analytics number | `analytics_service.summary`, optional frontend chart |
| Add an index | `database/indexes.py`, run `python -m scripts.init_db` |
| Change SLA hours | `models/grievance.py` `SLA_HOURS` (existing tickets keep their stored `sla_due_at` until priority changes) |

---

## 6. Naming and style conventions seen in the code

- Module docstring at the top of every file explaining purpose and key rules.
- Services take `db` first, then the acting user, then the target object, then data.
- Domain errors, never `HTTPException`, inside services.
- Timestamps via `datetime.now(UTC)`.
- Deterministic fallback for every LLM use, recorded in `state["degraded"]`.
- Comments explain why, not what.
- Line length around 100 (ruff).
