# 10 - Study Roadmap: What to Know and What to Study

A learning path for understanding, defending and extending this project. Topics are ordered by dependency. Each topic lists why it matters here, what to be able to explain, and where to see it in the code. Time estimates assume you already write Python.

---

## How to use this file

1. Do the **Stage 0** check. Skip what you know.
2. Work through stages in order. In each, read the code first, then the concept, then do the exercise.
3. Tick the "can you explain" questions out loud or on paper.

---

## Stage 0 - Prerequisites (skip if comfortable)

| Topic | Be able to | Time |
|---|---|---|
| Python typing, dataclasses, Protocol | Read `llm_factory.py` and say what `StructuredLLM` is for | 2 h |
| HTTP and REST basics | Explain status codes 401, 403, 404, 409, 422, 202 | 2 h |
| JSON and Pydantic | Explain validation versus parsing | 2 h |
| Git and virtualenvs | Create a venv, install requirements | 1 h |

---

## Stage 1 - Web backend foundations (about 6 h)

**FastAPI**
- Dependency injection (`Depends`), `Annotated` aliases, routers, response models, background tasks, middleware, lifespan, exception handlers.
- Code: `backend/main.py`, `backend/core/dependencies.py`, `backend/api/grievance_routes.py`.
- Questions: Why are routes `def` and not `async def`? How does `require_role` work? What runs after the response when `BackgroundTasks` is used?
- Exercise: add `GET /grievances/{t}/attachments/count` using a service function.

**Authentication and authorization**
- Password hashing (Argon2), JWT (claims, signing, expiry), refresh rotation, RBAC, IDOR.
- Code: `core/security.py`, `services/auth_service.py`, `tests/unit/test_security.py`.
- Questions: Why store only a hash of the refresh token? What does reuse detection protect against? Why read the role from the DB?
- Exercise: write a test showing a rotated refresh token cannot be reused and that all sessions then die.

---

## Stage 2 - Data layer (about 6 h)

**MongoDB**
- Documents versus rows, `_id`/ObjectId, indexes, unique and partial unique indexes, TTL indexes, atomic updates, aggregation, schema validation, why transactions are missing here.
- Code: `database/schema.py`, `database/indexes.py`, `services/grievance_service.py` (`_transition`), `services/analytics_service.py`.
- Questions: How does `uq_active_per_grievance` prevent two simultaneous workflows? Why filter the update on current status? What happens on a race?
- Exercise: write an aggregation that returns average resolution hours by category.

**State machines**
- Allowed transitions, guarding invalid moves, audit of changes.
- Code: `models/grievance.py` (`TRANSITIONS`), `grievance_service.change_status`.
- Exercise: draw the diagram from the table and mark which transitions only the system or the customer may perform.

---

## Stage 3 - LLM application basics (about 8 h)

| Topic | What to know |
|---|---|
| How LLMs behave | Probabilistic, can ignore instructions, can hallucinate; temperature; context windows; tokens |
| Prompting | System versus user message, role instructions, constraints, output formats |
| Structured output | Schema-constrained generation, validation, repair, why free-text parsing is fragile |
| Retries and failure | Transient versus permanent errors, backoff, budgets, fallbacks |
| Cost and latency | Calls per workflow, tokens, model size |

Code: `agents/llm_factory.py`, `agents/prompts.py`, `agents/schemas.py`, `tests/unit/test_llm_factory.py`, `tests/fakes.py`.

Questions:
- Why `include_raw=True` in `with_structured_output`?
- Which errors are not retried and why?
- Why does every retry spend from the budget?
- Why is customer text wrapped in tags?

Exercise: add a new schema and prompt (for example sentiment) and test it with `FakeLLM`.

---

## Stage 4 - Agentic workflows with LangGraph (about 10 h)

- StateGraph, nodes, edges, conditional edges, reducers, checkpointers, threads, `interrupt` and `Command(resume=...)`.
- Hybrid design: which steps need an LLM and which do not.
- Error routing: one error field, one escalation target.
- Idempotent side effects around resume.

Code (read in this order): `workflows/state.py` -> `edges.py` -> `grievance_graph.py` -> `nodes.py` -> `services/agent_service.py` -> each agent file.

Questions:
- Why does `await_approval` contain no side effects?
- How does the system know a run is paused? (`snap.next` in `_finalize`)
- What happens if two staff approve at once?
- How does the budget survive a pause?
- What does `_wrap` do for every node?

Exercises:
1. Add a node `sentiment` after classification that escalates very angry customers. Add its edge and a test.
2. Add a conditional edge that skips reflection when resolution confidence is above 0.9. Think about whether that is wise and write your argument.

Reading: LangGraph docs on persistence, human-in-the-loop, and conditional edges.

---

## Stage 5 - Retrieval-Augmented Generation (about 10 h)

Concepts:
- Embeddings and cosine similarity; normalised vectors and inner product.
- Chunking: size, overlap, boundaries, page metadata.
- Vector indexes: flat (exact) versus IVF/HNSW (approximate).
- Thresholds, top-k, "no answer" behaviour.
- Metadata filtering and access control.
- Metrics: precision, recall, hit rate.
- Improvements: hybrid BM25, reranking, query rewriting.

Code: `rag/` (all five files), `services/document_service.py`, `tests/unit/test_rag_components.py`, evaluation `evaluate_retrieval`.

Questions:
- Why does FAISS have `IndexIDMap2`? Why store text in MongoDB?
- What happens to old chunks when a document gets a new version?
- Why is the threshold 0.40, and when would you change it?
- Why does the filter loop widen `fetch`?

Exercises:
1. Print the scores for each corpus document for the `wrong_item` query. Try rewriting the policy text and watch the score.
2. Implement a BM25 scorer and combine it with vector score (reciprocal rank fusion). Measure with `evaluate_retrieval`.

---

## Stage 6 - AI safety and guardrails (about 6 h)

- Prompt injection (direct and indirect), jailbreaks, prompt leakage, excessive agency, insecure output handling.
- Defence in depth: normalise, detect, isolate, limit tools, require approval, check outputs.
- Why regex is not enough and what structural defences cover.

Code: `guardrails/*.py`, `tests/unit/test_guardrails.py`, `tests/agent_evaluation` injection case.

Questions:
- Why normalise before matching patterns?
- What is a canary string and what does it detect?
- Why is the deterministic validator authoritative?
- Name three ways the current input guard could be bypassed. How would structure still protect the system?

Reading: OWASP Top 10 for LLM Applications.

Exercise: write ten new injection strings, run them through `check_input`, and record which pass undetected. Add patterns, but also note that the system should still be safe if the string passes.

---

## Stage 7 - Observability and evaluation (about 6 h)

- Structured logging, request correlation, redaction.
- Metrics types (counter, histogram), label cardinality.
- Tracing (LangSmith, OpenTelemetry).
- Audit logs versus debug logs.
- LLM evaluation: labelled datasets, simulated reviewers, oracle runs, why a perfect oracle score proves nothing about the model.

Code: `observability/*.py`, `tests/agent_evaluation/harness.py`, `reports/gemini.json`, `services/analytics_service.py`.

Questions:
- Why use route templates instead of raw paths in metrics?
- What do the eight or more evaluation metrics each tell you?
- Why is routing accuracy 0.357 while classification accuracy is 1.0?

Exercise: add a metric "average confidence of resolutions that were rejected" to `compute_metrics`.

---

## Stage 8 - Testing strategy (about 4 h)

- Unit versus integration versus end-to-end versus evaluation.
- Test doubles: scripted LLM, hash embedder, disposable database.
- Testing failure paths (LLM down, tool failing, budget exceeded).

Code: `tests/`, especially `test_workflow.py`, `test_agents.py`, `conftest.py`.

Exercise: write a test where the LLM raises on classification, then assert that the grievance ends `escalated` and `degraded` contains `classification:rules`.

---

## Stage 9 - Frontend (about 3 h)

- Streamlit execution model (script reruns), session state, forms, `st.navigation`.
- Token handling and refresh in `utils/api.py`.

Code: `frontend/app.py`, `frontend/views/staff.py`, `utils/api.py`.

Exercise: add an "Assign" control for admins on the ticket detail page, if it is not already present; confirm the role gate on both client and server.

---

## What you must know to defend this project

Must-know facts (memorise):
- The nine agent steps and which use an LLM (intake, classification, resolution, reflection, compliance review, communication) versus rules (investigation, knowledge, escalation, compliance rules).
- The graph path and all escalation triggers.
- The four execution limits and their defaults.
- The six defence layers (input, isolation, tool, human approval, output, policy).
- The approval sequence and the atomic claim.
- The RAG flow, the 0.40 threshold, and the FAISS plus MongoDB split.
- The evaluation numbers and the three causes of low routing accuracy.
- The known limitations (section 5 in `09_PROJECT_SUMMARY.md`).

Must-be-able-to-do:
- Run the project from scratch and demo a ticket through approval.
- Trace one ticket through the logs, execution steps and audit entries.
- Add a field to a collection (Pydantic, schema validator, service, test).
- Add a new agent tool with an allow-list entry and a test.
- Explain one improvement from `05_PROBLEMS_AND_DECISIONS.md` and how you would measure it.

---

## Suggested 4-week plan

| Week | Focus | Output |
|---|---|---|
| 1 | Stages 1, 2 and running the system | Demo script done; can explain API and data model |
| 2 | Stages 3, 4 | Can trace the full workflow code; add the sentiment node exercise |
| 3 | Stages 5, 6 | Hybrid retrieval experiment; injection test list |
| 4 | Stages 7, 8, 9, then fix P2 and P1 | Updated evaluation report with before and after numbers |

## External resources (search by name)

- LangGraph documentation: persistence, interrupts, conditional edges.
- LangChain documentation: structured output.
- FastAPI tutorial: dependencies, security, background tasks.
- MongoDB manual: indexes (partial, TTL), `findOneAndUpdate`, aggregation, schema validation.
- FAISS wiki: index types and `IndexIDMap`.
- Sentence-Transformers documentation: `all-MiniLM-L6-v2`.
- OWASP Top 10 for LLM Applications.
- RFC 7519 (JWT) and the OWASP cheat sheets for authentication and password storage.
- Papers and posts on RAG evaluation, hybrid search and reranking.
