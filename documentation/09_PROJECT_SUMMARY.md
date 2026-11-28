# 09 - Project Summary

A one-stop overview: what CARE AI is, what is built, what is not, how good it is, and where it goes next.

---

## 1. Identity

| | |
|---|---|
| Name | CARE AI - Customer Assistance & Resolution Engine |
| Type | Agentic AI customer grievance management system |
| Language | Python 3.12 |
| Backend | FastAPI, LangGraph, LangChain, PyMongo |
| Data | MongoDB (11 collections plus checkpoints), FAISS vector index on disk |
| AI | Gemini (`gemini-3.1-flash-lite`) by default, Ollama optional; MiniLM embeddings |
| Frontend | Streamlit |
| Size | about 6,300 lines of backend Python, 800 frontend and scripts, 2,600 tests |
| Status | Backend, agent engine, evaluation harness, frontend and README built. Open items listed in section 5 |
| Last build status entry | 2026-11-27 |

## 2. The problem and the answer

**Problem.** Customer complaints need consistent, policy-based handling. Pure manual handling is slow. Pure automation is risky (wrong refunds, invented promises, security abuse).

**Answer.** An AI team prepares an evidence-backed recommendation and a person approves it. The system is fast where it is safe (reading, classifying, searching, drafting) and slow where it must be (approving).

## 3. Capability map

| Area | What exists |
|---|---|
| Accounts | Register, login, refresh rotation with reuse detection, logout, password change, profile, three roles, admin user management, audit of security events |
| Grievances | Ticket ids, filters, timeline, status machine with atomic transitions, SLA dates, assignment, priority and severity, internal notes, attachments with signature checks, reopen (max 3), one feedback per ticket, customer history view |
| AI workflow | 9 agent steps over a 17-node LangGraph, conditional routing, reflection, human approval interrupt, MongoDB checkpoints, idempotent execution, escalation on any failure, execution budgets |
| Knowledge | Upload pdf/docx/txt/csv/xlsx, versioning and archiving, chunking, embeddings, FAISS, role-based access, citations, relevance threshold, no-answer fallback, reindex and rebuild |
| Guardrails | Input (injection), isolation tags, tool allow-lists, forbidden tools, human-approval gate, output checks on customer messages, deterministic policy validator |
| Observability | Request ids, structured logs with redaction, Prometheus metrics, per-node traces in MongoDB, analytics and agent performance endpoints, audit log search, optional LangSmith and OpenTelemetry |
| Quality | About 186 passing tests, labelled evaluation harness with 8 or more metrics, saved reports |
| Frontend | Customer pages (submit, tickets, conversation, feedback, reopen); staff pages (queue, ticket detail with AI review, approvals, documents, analytics); admin audit page |

## 4. Numbers

| Item | Value |
|---|---|
| API endpoints | 48 (47 routed plus `/health`) |
| Agents | 9 |
| Graph nodes | 17 |
| Collections | 11 plus `checkpoints`, `checkpoint_writes` |
| Evaluation cases | 14, with 6 policy documents |
| Live evaluation | classification 1.0, routing 0.357, resolution quality 1.0, compliance 0.6, injection block 1.0, retrieval P/R 0.483/0.55, 29 s per workflow, 3.4 LLM calls |
| Defaults | refund limit 100, access token 30 min, refresh 7 days, chunk 800/120, top-k 4, threshold 0.40, 15 steps, 20 LLM calls, 50000 tokens, 120 s |

## 5. Not built or not working yet

Open problems (details and fixes in `05_PROBLEMS_AND_DECISIONS.md`):
1. P1 (refund amount) is fixed in code: the approver enters the amount. Not yet re-measured by a live evaluation.
2. P2 is partly fixed: safety, legal, fraud and manager-request text now escalates before the completeness check. Rude-agent and out-of-scope complaints can still end as "awaiting customer".
3. Retrieval quality is mediocre; one policy case is missed (P3, P4).
4. A restart can leave a workflow stuck (P6).
5. A customer reply does not restart the AI (P7).
6. Browser walk-through with real Gemini plus UI has not been done (build status 2.2).
7. Final acceptance checklist from the build prompt not yet fully ticked (build status 2.3).

Phase 3 items not started: hybrid BM25 plus reranking, Grafana dashboards, SLA auto-escalation job, background workers, PII detection service, load testing.

No payment system: an approved refund only records the decision.

## 6. File map (short)

```
CARE_AI/
  README.md, requirements.txt, pytest.ini, .env.example, .gitignore
  backend/
    main.py              app, middleware, error mapping, startup
    core/                config, security (JWT, Argon2), dependencies, exceptions
    api/                 6 routers: auth, users, grievances, agent, documents, admin
    services/            auth, grievance, agent, document, analytics, audit
    models/              pydantic models: user, grievance (state machine, SLA), document
    agents/              9 agents, llm_factory, prompts, schemas, budget, context
    workflows/           state, graph, nodes, edges, checkpoints
    tools/               registry and 3 tool modules
    guardrails/          input, output, tool, policy_validator
    rag/                 ingestion, chunking, embeddings, vector_store, retrieval
    observability/       logging, metrics, tracing
    database/            mongodb client, schema validators, indexes, setup
  frontend/              app.py, utils/ (api, ui), views/ (customer, staff)
  scripts/               init_db.py, create_admin.py
  tests/                 unit, integration, agent_evaluation, fakes
  data/                  documents, attachments, faiss_indexes (git-ignored contents)
  documentation/         this folder
```
A file-by-file walkthrough is in `11_CODE_MAP.md`.

## 7. The five ideas to remember

1. **Recommend, then approve.** No agent can execute anything.
2. **Evidence first.** No policy found means no AI answer, just escalation.
3. **Rules over models.** Deterministic validators are final.
4. **Fail toward humans.** Any error escalates; budgets cap cost.
5. **Measure it.** The evaluation harness shows real strengths and weaknesses.

## 8. Roadmap (suggested)

| Priority | Item | Why |
|---|---|---|
| 1 | Re-run the live evaluation to confirm the P1 and P2 fixes | Numbers in this file predate them |
| 2 | Order amounts so refunds can be validated, not just entered | Today the approver types the amount (P1 follow-up) |
| 3 | Stale execution reaper | Prevents stuck tickets (P6) |
| 4 | Retrieval tuning, then hybrid search and reranking | Raises automation rate (P3, P4) |
| 5 | Auto-run on customer reply | Completes the information loop (P7) |
| 6 | Worker queue for workflows | Durability and horizontal scale |
| 7 | SLA monitor | Business requirement |
| 8 | Persistent frontend sessions | Usability (P9) |
| 9 | Pin dependencies, remove unused ones | Maintenance |
| 10 | Rate limiting, CORS, HTTPS | Production readiness |

## 9. Where to read next

| If you want to... | Read |
|---|---|
| Run it | `01_GETTING_STARTED.md` |
| Understand behaviour | `02_TUTORIAL_HOW_IT_WORKS.md` |
| Understand structure | `03_SYSTEM_DESIGN_AND_ARCHITECTURE.md` |
| Learn the tools | `04_TECH_STACK_DEEP_DIVE.md` |
| Explain trade-offs | `05_PROBLEMS_AND_DECISIONS.md` |
| Prepare for interviews | `06_INTERVIEW_PREP.md` |
| Call the API | `07_MCP_API_REFERENCE.md` |
| Test and debug | `08_TESTING_OPERATIONS_TROUBLESHOOTING.md` |
| Learn what to study | `10_STUDY_ROADMAP.md` |
| Navigate the code | `11_CODE_MAP.md` |
| Look something up fast | `QUICK_REFERENCE.txt` |
