# CARE AI: Customer Assistance & Resolution Engine

Agentic AI grievance management system. A LangGraph multi-agent workflow analyses each customer grievance, retrieves cited company policy, and produces a resolution **recommendation**. A human support agent or admin must approve it before anything is executed.

| Layer | Technology |
|---|---|
| API | FastAPI, Pydantic v2, JWT (HS256) + rotating refresh tokens, Argon2id |
| Orchestration | LangGraph `StateGraph` with `MongoDBSaver` checkpoints and human interrupt |
| LLM | Gemini (default) or Ollama, behind a `StructuredLLM` protocol |
| Retrieval | FAISS flat index + MiniLM embeddings, chunk metadata in MongoDB |
| Storage | MongoDB (11 collections with JSON Schema validators) |
| Frontend | Streamlit (calls the FastAPI backend only) |
| Observability | structlog, Prometheus, optional LangSmith and OpenTelemetry, audit log |

Design rule: FastAPI owns authentication, authorization and business rules. LangGraph only orchestrates AI reasoning. Agents cannot approve or execute anything without a human decision. Refunds above `REFUND_AUTO_LIMIT` need an admin.

## Contents

1. [System architecture](#1-system-architecture)
2. [AI workflow](#2-ai-workflow)
3. [Customer perspective](#3-customer-perspective)
4. [Support agent perspective](#4-support-agent-perspective)
5. [Admin perspective](#5-admin-perspective)
6. [Ticket lifecycle](#6-ticket-lifecycle)
7. [Authentication and session flow](#7-authentication-and-session-flow)
8. [Knowledge base and RAG](#8-knowledge-base-and-rag)
9. [Guardrails and safety](#9-guardrails-and-safety)
10. [Data model](#10-data-model)
11. [Setup](#11-setup)
12. [Running](#12-running)
13. [Testing and agent evaluation](#13-testing-and-agent-evaluation)
14. [Assumptions and limitations](#14-assumptions-and-limitations)
15. [Further documentation](#15-further-documentation)

---

## 1. System architecture

A modular monolith: one backend process with strict module boundaries.

```mermaid
flowchart TB
    subgraph Client["Streamlit frontend :8501"]
        CUI[Customer pages]
        SUI[Support pages]
        AUI[Admin pages]
        API_CLIENT["utils/api.py<br/>HTTP client + token refresh"]
        CUI --> API_CLIENT
        SUI --> API_CLIENT
        AUI --> API_CLIENT
    end

    subgraph Backend["FastAPI backend :8000"]
        direction TB
        ROUTES["api/<br/>thin routers + require_role"]
        SERVICES["services/<br/>business rules"]
        CORE["core/<br/>config, security, dependencies"]
        WF["workflows/<br/>LangGraph graph, nodes, edges"]
        AGENTS["agents/<br/>9 agents, prompts, budget"]
        TOOLS["tools/<br/>guarded tool registry"]
        GUARD["guardrails/<br/>input, output, tool, policy"]
        RAG["rag/<br/>chunking, embeddings, retrieval"]
        OBS["observability/<br/>logs, metrics, traces"]

        ROUTES --> SERVICES
        ROUTES --> CORE
        SERVICES --> WF
        WF --> AGENTS
        AGENTS --> TOOLS
        AGENTS --> GUARD
        TOOLS --> RAG
        TOOLS --> SERVICES
    end

    API_CLIENT -- "HTTP/JSON + Bearer JWT" --> ROUTES

    SERVICES --> MONGO[(MongoDB<br/>11 collections + checkpoints)]
    WF --> MONGO
    RAG --> FAISS[("FAISS index<br/>data/faiss_indexes/")]
    RAG --> MONGO
    AGENTS --> LLM{{"Gemini or Ollama"}}
    OBS -.-> PROM[Prometheus /admin/metrics]
```

Dependency direction: `api -> services -> models, database, rag, workflows`; `workflows -> agents -> tools -> services, rag, database`; provider SDKs are imported only in `agents/llm_factory.py`.

---

## 2. AI workflow

The workflow starts when a customer submits a grievance (`AUTO_RUN_WORKFLOW=true`) or when staff run it manually. It runs as a FastAPI background task and checkpoints to MongoDB after every node.

### 2.1 Graph

```mermaid
flowchart TD
    START([Grievance submitted]) --> intake

    intake["intake<br/>completeness check + summary<br/>(input guardrail first)"]
    intake -- "injection / risk flag / error" --> escalate
    intake -- "incomplete" --> ask_info
    intake -- "complete" --> classification

    classification["classification<br/>category, severity, priority, confidence"]
    classification -- "critical severity / low confidence / error" --> escalate
    classification --> investigation

    investigation["investigation<br/>tools: customer profile, history"]
    investigation --> knowledge

    knowledge["knowledge (RAG)<br/>FAISS policy search + citations"]
    knowledge --> resolution

    resolution["resolution<br/>propose action from policy evidence"]
    resolution -- "action = escalate / error" --> escalate
    resolution --> reflection

    reflection["reflection<br/>single-pass critique and revision"]
    reflection --> compliance

    compliance["compliance<br/>deterministic rules, then LLM review"]
    compliance -- "failed / error" --> escalate
    compliance -- "passed" --> request_approval

    request_approval["request_approval<br/>create approval record"]
    request_approval --> await_approval

    await_approval{{"await_approval<br/>interrupt: wait for human"}}
    await_approval -- approved --> execute
    await_approval -- rejected --> reject

    execute["execute<br/>record approved resolution"]
    execute --> notify_resolved
    reject --> notify_rejected
    escalate["escalate<br/>hand off to human"] --> notify_escalated
    ask_info["ask_info<br/>request more detail"] --> notify_info

    notify_resolved["notify_resolved"] --> END
    notify_rejected["notify_rejected"] --> END
    notify_escalated["notify_escalated"] --> END
    notify_info["notify_info"] --> END
    END([End])

    investigation -. "error" .-> escalate
    knowledge -. "error" .-> escalate
    reflection -. "error" .-> escalate
    request_approval -. "error" .-> escalate
    execute -. "error" .-> escalate
```

Any node error (exception, tool denial, budget exceeded) is stored in `state["error"]` and routes to `escalate`. Routing logic is in `backend/workflows/edges.py`.

### 2.2 Agents

| Node | LLM | Responsibility |
|---|---|---|
| `intake` | Yes | Completeness check and summary. Input guard runs first. |
| `classification` | Yes (rules fallback) | Category, severity, priority, confidence. |
| `investigation` | Tools | Customer profile and ticket history. |
| `knowledge` | No (retrieval) | Cited policy chunks, or "no answer" below the 0.40 score threshold. |
| `resolution` | Yes | Proposes an action grounded in retrieved policy. |
| `reflection` | Yes | One critique pass that may replace the proposal. |
| `compliance` | Rules, then LLM | Deterministic policy checks the LLM cannot override, plus LLM review. |
| `request_approval` / `await_approval` | No | Persists the approval record, then interrupts the graph. |
| `notify_*` | Yes (template fallback) | Customer message, checked by the output guard. |
| `escalate` | Rules | Routes anything failed or risky to a human. |

### 2.3 Run and resume sequence

```mermaid
sequenceDiagram
    autonumber
    participant S as Staff / System
    participant API as FastAPI
    participant SVC as agent_service
    participant G as LangGraph
    participant DB as MongoDB

    S->>API: POST /agent/grievances/{t}/run
    API->>SVC: start_run (Idempotency-Key)
    SVC->>DB: insert execution (unique active per grievance)
    API-->>S: 202 ExecutionOut
    SVC->>G: invoke(initial_state) [background task]
    loop each node
        G->>DB: checkpoint state + trace step
    end
    G-->>SVC: stops at interrupt
    SVC->>DB: status = awaiting_approval

    S->>API: POST /agent/grievances/{t}/decision
    API->>SVC: record_decision
    SVC->>DB: find_one_and_update (decision: pending)
    API-->>S: 202
    SVC->>G: invoke(Command(resume=decision)) [background task]
    G->>DB: execute or reject, then notify
    SVC->>DB: status = completed, outcome
```

Execution status: `running`, `awaiting_approval`, `completed`, `failed`. Outcome: `resolved`, `rejected`, `escalated`, `awaiting_customer`.

### 2.4 Execution limits

| Limit | Value |
|---|---|
| Node iterations | 15 |
| LLM calls | 20 |
| Tokens | 50,000 |
| Wall time | 120 s |

### 2.5 Failure and idempotency

| Risk | Defence |
|---|---|
| Double run | Partial unique index: one `active` execution per grievance |
| Client retry | `Idempotency-Key` header with unique partial index |
| Double approval | `find_one_and_update` on `decision: pending`; loser receives 409 |
| Resume replays `execute` | `execute` skips if the ticket is already resolved by that approver |
| LLM outage | Per-agent deterministic fallback, recorded in `degraded[]` |
| Crash outside the graph | `_fail` marks the run `failed` and clears `active` |

---

## 3. Customer perspective

Customers self-register. They see only their own tickets, public messages and approved outcomes. Severity, internal notes, status reasons and unapproved proposals are never returned to them.

```mermaid
flowchart TD
    A([Register / Login]) --> B[Submit grievance<br/>category, subject, description,<br/>optional order reference + attachments]
    B --> C["Ticket created<br/>CARE-YYYYMMDD-XXXXXX<br/>status: submitted"]
    C --> D[AI workflow runs in background]
    D --> E{Outcome}
    E -- "need more info" --> F["Status: awaiting_customer<br/>message requests details"]
    F --> G[Customer replies on ticket]
    G --> H["Status: under_review<br/>staff re-run workflow"]
    H --> D
    E -- "recommendation ready" --> I["Staff review<br/>(customer sees under_review)"]
    E -- "escalated" --> J[Human handles case]
    I --> K{Staff decision}
    K -- approve --> L[Status: resolved<br/>resolution message]
    K -- reject --> M[Status: rejected<br/>explanation message]
    J --> L
    J --> M
    L --> N{Customer action}
    M --> N
    N -- "give feedback<br/>(1-5, once)" --> O([Closed / recorded])
    N -- "reopen<br/>(max 3)" --> P[Status: reopened] --> D
```

Customer API sequence:

1. `POST /auth/register`, `POST /auth/login`
2. `POST /grievances`, optionally `POST /grievances/{t}/attachments` (png, jpg, jpeg, pdf, txt)
3. Poll `GET /grievances/{t}`, `GET /grievances/{t}/timeline`
4. `POST /grievances/{t}/messages` to answer an information request
5. `POST /grievances/{t}/feedback` or `POST /grievances/{t}/reopen`

---

## 4. Support agent perspective

Support agents work the queue, review AI recommendations, and make the approval decision.

```mermaid
flowchart TD
    A([Login]) --> B[Ticket queue<br/>filter by status, priority, severity, category]
    B --> C[Open ticket<br/>timeline, messages, attachments]
    C --> D{AI run exists?}
    D -- no --> E["Run AI workflow<br/>POST /agent/grievances/{t}/run"]
    E --> F
    D -- yes --> F[AI review tab<br/>classification, proposal, citations,<br/>compliance result, workflow steps]
    F --> G{Execution status}
    G -- awaiting_approval --> H{Refund above limit?}
    H -- "yes, not admin" --> I[Escalate to admin<br/>403 on decision]
    H -- no --> J{Decision}
    J -- approve --> K["Approve<br/>(enter refund amount if required)"]
    J -- reject --> L[Reject with comment]
    K --> M[Workflow resumes: execute, notify customer]
    L --> N[Workflow resumes: reject, notify customer]
    G -- "escalated" --> O[Handle manually]
    O --> P["Internal note, status / priority change,<br/>POST .../resolution/manual"]
    G -- "awaiting_customer" --> Q[Wait for reply, then re-run workflow]
    C --> R[Add internal notes / public replies]
```

Support agent API sequence:

1. `GET /agent/approvals/pending`
2. `GET /agent/executions/{id}` (steps, citations, compliance)
3. `POST /agent/grievances/{t}/decision`
4. If escalated: internal note via `POST /grievances/{t}/messages`, then `POST /grievances/{t}/resolution/manual`

---

## 5. Admin perspective

Admins have all support capabilities plus user management, assignment, the knowledge base, performance reporting and the audit log.

```mermaid
flowchart TD
    A([Admin bootstrap<br/>scripts.create_admin]) --> B[Login]
    B --> C[User management]
    B --> D[Knowledge base]
    B --> E[Ticket operations]
    B --> F[Monitoring]

    C --> C1["Create staff accounts<br/>POST /users"]
    C --> C2["Change role / activate / deactivate<br/>(not self; revokes sessions)"]

    D --> D1["Upload policy<br/>POST /documents"]
    D1 --> D2["Extract, chunk, embed, index<br/>(new version archives previous)"]
    D --> D3[Reindex / rebuild index / delete]
    D --> D4["Verify retrieval<br/>POST /documents/search"]

    E --> E1["Assign to support agent<br/>POST /grievances/{t}/assign"]
    E --> E2[Approve refunds above REFUND_AUTO_LIMIT]
    E --> E3[All support-agent actions]

    F --> F1["Analytics<br/>GET /admin/analytics"]
    F --> F2["Agent performance<br/>GET /admin/agent-performance"]
    F --> F3["Audit log<br/>GET /admin/audit-logs"]
    F --> F4["Prometheus metrics<br/>GET /admin/metrics"]
```

### Role matrix

| Capability | Customer | Support agent | Admin |
|---|:---:|:---:|:---:|
| Submit, view own tickets, reply, feedback, reopen | Yes | | |
| View all tickets, notes, timeline | | Yes | Yes |
| Change status and priority, escalate | | Yes | Yes |
| Run AI workflow, approve or reject | | Yes | Yes |
| Approve refund above limit | | | Yes |
| Assign tickets | | | Yes |
| Manage users and roles | | | Yes |
| Manage knowledge base | | | Yes |
| Agent performance, audit log, metrics | | | Yes |
| Analytics | | Yes | Yes |

---

## 6. Ticket lifecycle

Status changes follow the transition table in `backend/models/grievance.py`. Updates filter on the current status, so a concurrent change fails with 409.

```mermaid
stateDiagram-v2
    [*] --> submitted
    submitted --> under_review
    submitted --> escalated
    submitted --> rejected

    under_review --> awaiting_customer
    under_review --> pending_approval
    under_review --> escalated
    under_review --> resolved
    under_review --> rejected

    awaiting_customer --> under_review: customer replies
    awaiting_customer --> escalated
    awaiting_customer --> closed

    pending_approval --> under_review
    pending_approval --> resolved: approved
    pending_approval --> rejected: rejected
    pending_approval --> escalated

    escalated --> under_review
    escalated --> resolved
    escalated --> rejected

    resolved --> closed
    resolved --> reopened: customer, max 3
    closed --> reopened
    rejected --> reopened
    rejected --> closed

    reopened --> under_review
    reopened --> escalated
```

`resolved` and `reopened` cannot be set through the manual status endpoint. They result from an approval decision and a customer reopen.

---

## 7. Authentication and session flow

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant API as FastAPI
    participant DB as MongoDB

    C->>API: POST /auth/login {email, password}
    API->>DB: find user, verify Argon2id hash
    API->>DB: store SHA-256 hash of refresh token
    API-->>C: access_token (30 min), refresh_token

    C->>API: request + Authorization: Bearer access_token
    API->>API: verify signature, issuer, type, expiry
    API->>DB: load user, read role from DB
    API-->>C: response (403 if role not permitted)

    C->>API: POST /auth/refresh {refresh_token}
    API->>DB: lookup hash
    alt token valid and unused
        API->>DB: revoke old, issue new pair
        API-->>C: new token pair
    else token already rotated
        API->>DB: revoke all sessions of user
        API-->>C: 401
    end
```

Key points: the role is read from the database on every request, not from the token. Login errors are identical for unknown email and wrong password. Role changes, deactivation and password changes revoke sessions.

---

## 8. Knowledge base and RAG

### 8.1 Ingestion (admin)

```mermaid
flowchart LR
    A[Upload<br/>pdf, docx, txt, csv, xlsx] --> B[Validate<br/>extension, size, magic bytes]
    B --> C{Same title and<br/>same SHA-256?}
    C -- yes --> X[409 duplicate]
    C -- no --> D[Extract text]
    D --> E[Chunk]
    E --> F[Embed<br/>MiniLM]
    F --> G[(FAISS index)]
    E --> H[(knowledge_chunks<br/>faiss_id mapping)]
    A --> I[(knowledge_documents<br/>version n+1, previous archived)]
```

A failed indexing run leaves the document with `status=failed`. Retry with `POST /documents/{id}/reindex`.

### 8.2 Retrieval (agent or user)

```mermaid
flowchart LR
    Q[Query] --> E[Embed query]
    E --> S[FAISS top-k search]
    S --> M[Join chunk metadata<br/>from MongoDB]
    M --> R{Filters}
    R -- "role not allowed /<br/>archived / wrong doc_type" --> D[Drop]
    R -- pass --> T{Best score >= 0.40?}
    T -- yes --> OK["sufficient = true<br/>citations: title, version, page, score, text"]
    T -- no --> NA["sufficient = false<br/>no-answer, resolution escalates or asks"]
```

---

## 9. Guardrails and safety

```mermaid
flowchart LR
    IN[Customer text] --> IG{Input guard<br/>normalise + injection patterns}
    IG -- flagged --> ESC[Escalate<br/>no LLM call]
    IG -- clean --> AG[Agents]
    AG --> TG{Tool guard<br/>per-agent allow-list<br/>+ global forbidden list}
    TG -- denied --> ESC
    TG -- allowed --> TL[Read-only tools]
    AG --> PV{Policy validator<br/>deterministic rules}
    PV -- fail --> ESC
    PV -- pass --> HA{Human approval<br/>approver re-checked in DB}
    HA --> EX[Execute]
    EX --> OG{Output guard<br/>customer message}
    OG -- blocked --> TPL[Template message]
    OG -- ok --> OUT[Customer]
```

| Guardrail | Behaviour |
|---|---|
| Input guard | Text normalisation and injection patterns. Flagged text never reaches an LLM. |
| Tool guard | Per-agent allow-list. Always forbidden: `approve_refund`, `execute_refund`, `issue_payment`, `delete_grievance`, `delete_user`, `change_role`, `change_permissions`, `update_user`, `send_email_unreviewed`. |
| Policy validator | Fixed rules the LLM cannot override. |
| Output guard | Blocks prompt leaks, abuse, guarantees, invented amounts, unexpected emails and invented timeframes. |
| Approval gate | No execution without an authenticated staff decision. Refund limit is checked at decision and again at execution. |
| Budget | Caps on iterations, LLM calls, tokens and time. |

Agent tools (`backend/tools/registry.py`): `get_customer_profile`, `get_customer_history`, `search_policies`, `recommend_escalation`. All are read-only.

---

## 10. Data model

```mermaid
erDiagram
    users ||--o{ refresh_tokens : has
    users ||--o{ grievances : submits
    grievances ||--o{ grievance_messages : contains
    grievances ||--o{ grievance_attachments : has
    grievances ||--o{ agent_executions : "processed by"
    agent_executions ||--o{ agent_approvals : requires
    grievances ||--o| feedback : receives
    knowledge_documents ||--o{ knowledge_chunks : "split into"
    users ||--o{ audit_logs : acts
    agent_executions }o--|| checkpoints : "thread_id"
```

| Collection | Purpose | Key constraint |
|---|---|---|
| `users` | Accounts and roles | unique `email` |
| `refresh_tokens` | Hashed session tokens | unique `token_hash`, TTL on `expires_at` |
| `grievances` | Tickets, status history, proposed and actual resolution | unique `ticket_id` |
| `grievance_messages` | Public messages and internal notes | index on grievance + time |
| `grievance_attachments` | File metadata | index on grievance |
| `agent_executions` | One AI run with step trace | unique `thread_id`; unique partial `grievance_id` where `active=true` |
| `agent_approvals` | Human decision records | index on execution, decision |
| `knowledge_documents` | Policy documents and versions | unique partial (`sha256`, `version`) |
| `knowledge_chunks` | Text chunks and FAISS mapping | unique `faiss_id` |
| `audit_logs` | Append-only audit trail | indexes on actor, action, resource |
| `feedback` | Customer ratings | unique `grievance_id` |

LangGraph adds `checkpoints` and `checkpoint_writes`. Validators are in `backend/database/schema.py`, indexes in `backend/database/indexes.py`.

---

## 11. Setup

Requires Python 3.12 and a reachable MongoDB.

```bash
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in MONGO_URI, GEMINI_API_KEY, JWT_SECRET
python -m scripts.init_db   # database, collections, validators, indexes
python -m scripts.create_admin --email you@example.com --name "Your Name"
```

`init_db` is idempotent. `--drop` drops the database first and asks for confirmation.

Key configuration:

| Variable | Purpose |
|---|---|
| `MONGO_URI` (alias `MONGODB_URI`) | MongoDB connection |
| `GEMINI_API_KEY` (alias `GOOGLE_API_KEY`) | LLM access |
| `JWT_SECRET` | Token signing |
| `DB_NAME` | Database name (default `care_ai`) |
| `LLM_PROVIDER` | `gemini` (default) or `ollama` |
| `REFUND_AUTO_LIMIT` | Refund amount above which an admin must approve |
| `AUTO_RUN_WORKFLOW` | Start the workflow on grievance creation |
| `CARE_API_URL` | Backend URL used by the frontend (default `http://localhost:8000`) |

---

## 12. Running

```bash
uvicorn backend.main:app --reload     # API on :8000, Swagger at /docs
streamlit run frontend/app.py         # UI on :8501
```

Run a single uvicorn worker. The FAISS index is held in process memory and is not shared across workers.

---

## 13. Testing and agent evaluation

```bash
python -m pytest -q
```

Integration tests use disposable databases that are dropped afterwards and a scripted fake LLM.

Labelled grievances in `tests/agent_evaluation/dataset.json` run through the real workflow against a disposable database and the corpus in `tests/agent_evaluation/corpus/`.

```bash
python -m tests.agent_evaluation.run_eval --llm oracle   # offline wiring check, no API calls
python -m tests.agent_evaluation.run_eval --llm gemini   # real model, about 80-100 calls
```

Reports are written to `tests/agent_evaluation/reports/<name>.json`.

Metrics: classification accuracy, routing accuracy, retrieval precision and recall, no-answer accuracy, resolution quality, policy compliance, tool success, approval and rejection rate (simulated reviewer), average workflow time, prompt-injection block rate.

The `oracle` run answers from the labels, so it verifies the pipeline, not model quality. Only the `gemini` run measures the model.

---

## 14. Assumptions and limitations

Assumptions:

- A standalone MongoDB has no multi-document transactions. The design uses atomic single-document updates, state filters, unique indexes and idempotency keys instead.
- Ticket IDs follow `CARE-YYYYMMDD-XXXXXX`.
- No payment system exists. Executing an approved refund records the resolution on the grievance and moves no money.

Limitations:

- Streamlit keeps tokens in server-side session state. Reloading the tab logs the user out.
- A customer reply to an information request does not restart the workflow. Staff re-run it.
- The workflow runs in the API process via `BackgroundTasks`. A restart mid-run leaves the execution `running` and blocks the ticket until it is cleared. There is no reaper job.
- Not built: hybrid BM25 search and reranking, Grafana dashboards, SLA auto-escalation, background workers, PII detection service, login rate limiting, load testing.
- Ollama needs `pip install langchain-ollama`.
- Gemini free-tier quotas can throttle a full evaluation run.

---

## 15. Further documentation

The `documentation/` folder holds the detail behind this README.

| File | Topic |
|---|---|
| `01_GETTING_STARTED.md` | Installation walkthrough |
| `02_TUTORIAL_HOW_IT_WORKS.md` | End-to-end explanation |
| `03_SYSTEM_DESIGN_AND_ARCHITECTURE.md` | Layers, data model, concurrency, security |
| `04_TECH_STACK_DEEP_DIVE.md` | Technology choices and full config reference |
| `05_PROBLEMS_AND_DECISIONS.md` | Design problems and decisions |
| `07_MCP_API_REFERENCE.md` | REST API and agent tool reference |
| `08_TESTING_OPERATIONS_TROUBLESHOOTING.md` | Testing and operations |
| `11_CODE_MAP.md` | Code navigation |
| `12_CUSTOMER_GUIDE.md`, `13_ADMIN_GUIDE.md`, `14_SUPPORT_AGENT_GUIDE.md` | Role guides |
| `15_WHERE_AGENTIC_AI_IS_USED.md` | Agentic vs. conventional code |
| `16_DEMO_WALKTHROUGH.md` | Demo script |
| `CARE_AI_Application_Scope.txt`, `CARE_AI_Build_Status.txt` | Scope and build status |
