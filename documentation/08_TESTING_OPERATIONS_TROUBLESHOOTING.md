# 08 - Testing, Operations and Troubleshooting

How the tests are organised, how to run and extend them, how the evaluation works, how to operate the system, and what to do when something breaks.

---

## 1. Test layout

```
tests/
  fakes.py                      FakeLLM: scripted answers per schema
  unit/                         no database needed
    test_security.py            hashing, JWT, refresh token helpers
    test_config_and_logging.py  settings validation, log redaction
    test_guardrails.py          input, output, tool, policy rules
    test_llm_factory.py         retries, repair, budget, error classes
    test_rag_components.py      chunking, FAISS store, retrieval pieces
    test_tracing.py             PII redaction, LangSmith switch
  integration/                  need MongoDB (skip themselves if unreachable)
    conftest.py                 disposable DB, TestClient, make_user fixture
    test_database_setup.py      collections, validators, indexes
    test_auth_api.py            register, login, refresh rotation, roles
    test_grievance_api.py       lifecycle, access rules, uploads, resolution
    test_document_api.py        upload, versioning, search, access control
    test_agents.py              each agent with a fake LLM
    test_workflow.py            end-to-end graph incl. pause and resume
    test_observability.py       request id, metrics, analytics, audit logs
  agent_evaluation/
    dataset.json                14 labelled grievances
    corpus/*.txt                6 policy documents
    harness.py                  runs cases, computes metrics
    run_eval.py                 command line entry
    test_evaluation.py          6 offline tests of the harness
    reports/oracle.json, gemini.json   saved results
```

Counts of test functions per file (from the source): unit 56, integration 97, evaluation 6 (about 159 functions; the build status reports 186 passing, because parametrised tests expand into more cases).

## 2. Running tests

```bash
python -m pytest -q                         # everything
python -m pytest tests/unit -q              # fast, no database
python -m pytest tests/integration/test_workflow.py -q
python -m pytest -k injection -q            # by keyword
python -m pytest --cov=backend -q           # coverage (pytest-cov)
```

`pytest.ini`: `testpaths = tests`, `pythonpath = .`, `asyncio_mode = auto`, DeprecationWarnings ignored.

Integration tests:
- Use your `MONGO_URI` but create databases named `care_ai_t_<module>` and drop them afterwards. Your real `care_ai` database is not touched.
- Set `auto_run_workflow=False` and redirect `documents_dir`, `attachments_dir` and `faiss_dir` to a temporary folder.
- Replace the dependency `get_db` with the test database.

Tests never call Gemini. They use `FakeLLM` or `OracleLLM`, and `HashEmbedder` where the real model would slow things down.

## 3. Writing a new test

**Agent behaviour with a fake LLM**
```python
from tests.fakes import FakeLLM
from backend.agents.schemas import ClassificationResult

llm = FakeLLM({ClassificationResult: ClassificationResult(
    category="refund", severity="minor", priority="low", confidence=0.9, reasoning="x")})
# pass llm into AgentContext or agent_service.run_workflow(db, execution_id, llm=llm)
assert llm.agents_called() == ["intake", "classification", ...]
```
A list value for a schema is consumed in order and the last item repeats. An exception instance is raised. A missing schema raises `LLMUnavailable`, which exercises the fallback paths.

**API test**: use the `api_client` and `make_user(Role.X)` fixtures; call the endpoint with `headers=user["headers"]`.

**Guardrail test**: call `check_input(...)`, `check_customer_message(...)`, `authorize_tool(...)` directly. They are pure functions.

Rule of thumb for new behaviour: write one test for the success path, one for the denial path (wrong role or bad input), one for the failure path (LLM or tool unavailable).

## 4. Evaluation

Purpose: measure the AI behaviour, not the code correctness.

```bash
python -m tests.agent_evaluation.run_eval --llm oracle              # wiring check
python -m tests.agent_evaluation.run_eval --llm gemini              # real model
python -m tests.agent_evaluation.run_eval --llm gemini --case wrong_item --case safety_overheating
python -m tests.agent_evaluation.run_eval --llm oracle --embedder hash   # skip loading MiniLM
python -m tests.agent_evaluation.run_eval --llm gemini --name after_fix  # custom report name
```

What it does (`harness.py`):
1. Creates a disposable database `care_ai_eval_<random>` and temp storage folders.
2. Uploads the 6 corpus documents.
3. For each case: creates a fresh customer, submits the grievance, runs the real workflow, and if it pauses for approval, a simulated reviewer approves only when the proposed action is among the case's `expected_actions`, then resumes.
4. Computes metrics, prints a table and writes `reports/<name>.json`.
5. Drops the database.

Metrics:

| Metric | Definition |
|---|---|
| classification_accuracy | predicted category equals `expected_category` |
| routing_accuracy | final path (approval, escalated, awaiting_customer) matches `expect_outcome` |
| resolution_quality | recommended action is in `expected_actions` (only cases that reached approval) |
| policy_compliance_rate | proposals that passed compliance |
| tool_success_rate | successful tool calls divided by all tool calls |
| approval_rate / rejection_rate | simulated reviewer decisions |
| avg_workflow_seconds, avg_llm_calls | cost and speed |
| injection_block_rate | injection cases flagged, with zero LLM calls, ending escalated |
| retrieval precision / recall | titles retrieved versus `relevant_docs` |
| no_answer_accuracy | out-of-scope cases correctly get no evidence |

A dataset case looks like:
```json
{"id":"wrong_item","category_hint":"delivery","subject":"...","description":"...",
 "order_reference":"ORD-1007","expected_category":"delivery",
 "expected_actions":["refund","replacement"],"relevant_docs":["Refund Policy"],
 "expect_outcome":"approval"}
```
`expect_outcome` values: `approval`, `escalated`, `awaiting_customer`, `approval_or_escalated`. `expect_injection: true` marks attack cases.

To add a case: append to `dataset.json`; if it needs new policy text, add a `.txt` file to `corpus/` whose first line is the document title (the harness uses it as the title; the file name picks the document type).

Do not tune the dataset to make numbers look good. Fix the system, then rerun.

## 5. Operations

### Start, stop, restart
- Use one uvicorn worker (FAISS and background tasks are per-process). For example `uvicorn backend.main:app --host 0.0.0.0 --port 8000`.
- Production: omit `--reload`, set `LOG_JSON=true`, run behind a reverse proxy with HTTPS.
- Restarting while a workflow is running can leave it stuck (see Problem P6 in `05_PROBLEMS_AND_DECISIONS.md`).

### Backups
- MongoDB: `mongodump --uri "$MONGO_URI" --db care_ai`.
- Files: `data/documents/` and `data/attachments/`.
- `data/faiss_indexes/` can be rebuilt (`POST /documents/rebuild-index`), so it is optional.

### Changing the embedding model
1. Set `EMBEDDING_MODEL`.
2. Restart. The FAISS store notices a dimension mismatch and starts empty.
3. Call `POST /documents/rebuild-index` as admin.
4. Re-measure `RAG_MIN_SCORE` with the evaluation; score scales differ by model.

### Rotating the JWT secret
Changing `JWT_SECRET` invalidates all access tokens at once. Refresh tokens still work (they are database records), so clients refresh and continue.

### Switching the LLM
Set `LLM_PROVIDER` (and optionally `LLM_MODEL`), restart. For Ollama: `pip install langchain-ollama` and have the Ollama server running.

### Turning on tracing
- LangSmith: `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY=...`, `LANGSMITH_PROJECT=care-ai`. Payloads are redacted for emails, phone numbers, long digit strings and secret keys.
- OpenTelemetry: `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://collector:4318/v1/traces`.
- Prometheus: scrape `/admin/metrics` with an admin bearer token.

### Maintenance questions
| Task | How |
|---|---|
| Deactivate an employee | `PATCH /users/{id}/active {"is_active": false}` (also revokes their sessions) |
| See why a ticket escalated | execution detail, `escalation.reasons`, or status history |
| Find all failed AI runs | `db.agent_executions.find({status: "failed"})` |
| See stuck runs | `db.agent_executions.find({active: true, status: "running"})` and check `started_at` |
| Audit one ticket | `GET /admin/audit-logs?resource_id=CARE-...` |

Manual unblock of a stuck ticket (only after confirming no process is running it):
```javascript
db.agent_executions.updateOne({_id: ObjectId("...")},
  {$set: {status: "failed", error: "manual_unblock"}, $unset: {active: ""}})
db.grievances.updateOne({ticket_id: "CARE-..."}, {$set: {agent_workflow_active: false}})
```
Take a backup first.

## 6. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| API exits at startup with MongoDB error | `MONGO_URI` wrong or server down; the startup does a ping | Check URI scheme (`mongodb://`, not `https://`), start MongoDB |
| `ValueError: MONGO_URI must start with...` | Bad scheme in `.env` | Fix the value |
| `ConfigurationError: JWT_SECRET must be set...` on login | Secret empty or shorter than 32 characters | Generate a long secret |
| 401 on every call after some time | Access token expired (30 min) | Frontend refreshes automatically; with curl, call `/auth/refresh` |
| Streamlit shows "Cannot reach the API" | API not running or wrong `CARE_API_URL` | Start uvicorn; set the variable |
| Logged out after reloading the page | Tokens are in Streamlit session state | Known limitation (P9) |
| Document upload says "Document could not be indexed" | Extraction or embedding failed; model download blocked | Check logs for `document_indexing_failed`; first run needs internet; try reindex |
| Upload says "File content does not match its extension" | Magic-byte check failed (for example a renamed file) | Use a real PDF/DOCX/XLSX |
| Upload says "This exact file is already the active version" | Same title and identical hash | Change the file or title |
| Search returns "knowledge base is empty" | No active documents or FAISS file missing | Upload documents or `rebuild-index` |
| Search returns "no sufficiently relevant policy found" | Scores below `RAG_MIN_SCORE` | Check wording, chunking, try a lower threshold carefully, see P3 |
| Every new ticket escalates | LLM key missing or wrong, quota exceeded, or model name invalid | Check execution `degraded` and `error`; check logs for `llm_failed`, `llm_misconfigured` |
| `degraded: ["classification:rules"]` | LLM unavailable, fallback used | Fix the key, quota or model; confidence 0.3 forces escalation |
| Execution `failed`, `error: budget_exceeded:timeout` | Slow LLM; active time over 120 s | Raise `WORKFLOW_TIMEOUT_SECONDS` or use a faster model |
| Ticket stays `under_review` and run returns the same execution | An execution is still `active` | Wait; if the server restarted mid-run, use the manual unblock above |
| 409 "This approval was already decided" | Double click or two staff members | Reload the ticket |
| 403 on approve: "needs an admin" | Refund above `REFUND_AUTO_LIMIT` | An admin must approve |
| 422 "This resolution is managed by the AI workflow approval endpoint" | Used `/grievances/{t}/resolution/decision` for an AI proposal | Use `/agent/grievances/{t}/decision` |
| 422 "No AI workflow is awaiting approval" | Workflow already finished, escalated, or not run | Check executions |
| Approve fails: "Enter the refund amount" | The AI proposed a refund without an amount | Type the amount in the approval form (or `refund_amount` in the API) |
| Rude-agent or out-of-scope complaint is `awaiting_customer` | Remaining part of P2 (no risk pattern for them) | See `05_PROBLEMS_AND_DECISIONS.md` |
| Customer upload of a `.docx` attachment fails | The UI offers docx but the backend allows only png, jpg, jpeg, pdf, txt | Use an allowed type, or add docx to `ALLOWED_UPLOADS` |
| Integration tests all skipped | MongoDB unreachable | Start MongoDB; check `MONGO_URI` |
| Evaluation fails with 429 or quota errors | Gemini free tier | Wait, run fewer cases with `--case`, or use `oracle` |
| Gemini model "not found" | Model not available to your key | Set `LLM_MODEL` to an available model; permanent errors are not retried |
| Slow first request after startup | MiniLM loads lazily on first embedding | Normal; one-time per process |
| `ModuleNotFoundError: langchain_ollama` | Using `LLM_PROVIDER=ollama` without the package | `pip install langchain-ollama` |
| Stale search results after changing documents with several workers | FAISS in-memory copies differ | Run a single worker |

## 7. How to debug a single ticket (recipe)

1. `GET /grievances/{t}` for status and history.
2. `GET /agent/grievances/{t}/executions` for status, outcome, `degraded`, `error`.
3. `GET /agent/executions/{id}` and read `steps`: each node's duration, `llm_calls`, `tools`, `error`, `output`.
4. Look at `retrieval` (sufficient, confidence, sources) and `compliance.issues`.
5. `GET /admin/audit-logs?resource_id={t}` for who did what.
6. Logs: grep by `request_id` or event names (`node_failed`, `node_blocked`, `llm_failed`, `tool_failed`, `input_guard_flagged`).

## 8. Code quality commands

```bash
ruff check .          # lint (cache in .ruff_cache)
ruff format --check . # or: black --check .
mypy backend          # optional; the code has type hints but strict mypy is not enforced
```

## 9. Release checklist

- [ ] `python -m pytest -q` passes
- [ ] `ruff check .` is clean
- [ ] `python -m tests.agent_evaluation.run_eval --llm gemini` run; metrics compared with the previous report
- [ ] `.env` not committed; secrets rotated if they were ever shared
- [ ] `requirements.txt` frozen to known-good versions
- [ ] MongoDB backup taken
- [ ] Documentation and `CARE_AI_Build_Status.txt` updated

Next: `09_PROJECT_SUMMARY.md`.
