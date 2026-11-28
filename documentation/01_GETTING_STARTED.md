# 01 - Getting Started

How to install, configure, start and verify CARE AI on your machine, and what to do on the first day.

Read order for the whole documentation set is in `00_INDEX.md`.

---

## 1. What you are starting

CARE AI (Customer Assistance & Resolution Engine) is three programs that run together:

| Program | What it is | Started with | Port |
|---|---|---|---|
| MongoDB | The database. You run it yourself. | your own install | 27017 |
| FastAPI backend | Business rules, auth, AI workflow | `uvicorn backend.main:app --reload` | 8000 |
| Streamlit frontend | The web UI for customers, staff and admins | `streamlit run frontend/app.py` | 8501 |

The frontend only talks to the backend over HTTP. The backend talks to MongoDB, to the FAISS index files on disk, and to the Gemini API.

---

## 2. Prerequisites

| Requirement | Why | Check |
|---|---|---|
| Python 3.12 | The code uses 3.12 features (`StrEnum`, `datetime.UTC`, `X | None` syntax). | `python --version` |
| MongoDB reachable at `MONGO_URI` | All data lives there. A standalone server is enough. | `mongosh` or the `/health` endpoint later |
| A Gemini API key | The default LLM. Without it the app still runs but falls back to rules (see section 9). | https://aistudio.google.com |
| Internet on first run | `sentence-transformers/all-MiniLM-L6-v2` (about 90 MB) downloads the first time documents are embedded. | |

You do not need Docker, Redis or any message queue.

---

## 3. Install

From the project root (`CARE_AI/`):

```bash
# 1. Use the virtual environment that already exists in the repo folder
source .venv/bin/activate

# If it does not exist, create it:
#   python3.12 -m venv .venv && source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt
```

`requirements.txt` is grouped by purpose (backend, auth, database, frontend, LangChain/LangGraph, guardrails, RAG, document processing, observability, testing, code quality). It does not pin versions.

Ollama is optional and not in the file. If you want it, run `pip install langchain-ollama`.

---

## 4. Configure `.env`

```bash
cp .env.example .env
```

Fill in at least these three:

| Variable | Meaning | Example |
|---|---|---|
| `MONGO_URI` | MongoDB connection string. Must start with `mongodb://` or `mongodb+srv://`. | `mongodb://localhost:27017` |
| `GEMINI_API_KEY` | Google AI Studio key. | `AIza...` |
| `JWT_SECRET` | Signing key for access tokens. Must be at least 32 characters. | output of `python -c "import secrets; print(secrets.token_urlsafe(48))"` |

The app refuses to issue tokens if `JWT_SECRET` is shorter than 32 characters.

Aliases accepted by the config: `MONGODB_URI` for `MONGO_URI`, `GOOGLE_API_KEY` for `GEMINI_API_KEY`.

Never commit `.env`. It is in `.gitignore`. Secrets are stored as `SecretStr` so they do not appear in logs or `repr`.

The full list of variables is explained in `04_TECH_STACK_DEEP_DIVE.md`, section "Configuration reference".

---

## 5. Create the database

```bash
python -m scripts.init_db
```

This creates the `care_ai` database, 11 collections with JSON Schema validators, and all indexes. It is safe to run again. Use `--drop` to wipe the database first (it asks you to type the database name).

The API also runs the same setup on startup (`lifespan` in `backend/main.py`), so forgetting this step is not fatal. Running it explicitly shows you errors early.

## 6. Create the first admin

Public registration only creates customers. The first admin must be created from the command line:

```bash
python -m scripts.create_admin --email you@example.com --name "Your Name"
```

The password is read from a hidden prompt (8 to 128 characters, at least one letter and one digit).

Further staff accounts are created by an admin through `POST /users` (see `07_MCP_API_REFERENCE.md`). The Streamlit UI has no screen for this yet, so use `/docs` (Swagger) at http://localhost:8000/docs.

---

## 7. Run

Open two terminals, both with the venv active.

Terminal 1, the API:
```bash
uvicorn backend.main:app --reload
```
Check: http://localhost:8000/health returns `{"status":"ok"}`. Interactive API docs: http://localhost:8000/docs.

Terminal 2, the UI:
```bash
streamlit run frontend/app.py
```
Open http://localhost:8501. If the API runs elsewhere, set `CARE_API_URL` first:
```bash
CARE_API_URL=http://other-host:8000 streamlit run frontend/app.py
```

---

## 8. First-day walkthrough (15 minutes)

This is the shortest path to see every important behaviour once.

1. **Log in as admin** in the UI.
2. **Upload policies.** Go to Documents. Upload the sample policy files from `tests/agent_evaluation/corpus/` (`refund_policy.txt`, `warranty_policy.txt`, `replacement_policy.txt`, and so on). Give each a title and a document type. Wait until the status shows `active`.
3. **Test retrieval.** On the same page use the search box with "refund for defective phone". You should see cited chunks and a confidence score. If you get "no sufficiently relevant policy found", the knowledge base is empty or the wording is far from your documents.
4. **Log out and register a customer** (Register tab).
5. **Submit a grievance** as the customer. Pick a category such as `product_defect`, write a description with at least five words, add an order reference like `ORD-1001`.
6. **Watch the ticket.** The AI workflow starts automatically (`AUTO_RUN_WORKFLOW=true`). It takes roughly 20 to 40 seconds with Gemini. The customer sees only the public conversation.
7. **Log in as admin again.** Open AI approvals. You should see a pending recommendation, for example "replacement" with cited policy text.
8. **Approve it.** The workflow resumes, the grievance becomes `resolved`, and the customer gets a drafted message.
9. **Open Audit log** and look for `agent.workflow_start`, `agent.approval_approved`, `grievance.status_change`.
10. **Open Analytics** to see counts, SLA numbers and AI outcome statistics.

If step 6 shows `escalated` instead of a pending approval, that is often correct behaviour. See `02_TUTORIAL_HOW_IT_WORKS.md` for why a case escalates, and `08_TESTING_OPERATIONS_TROUBLESHOOTING.md` for the known weak spots.

---

## 9. What happens without an API key

The LLM layer never crashes the workflow. If `GEMINI_API_KEY` is missing:
- Intake uses a rule (at least 5 words means complete).
- Classification uses the customer's own category with confidence 0.3.
- Because 0.3 is below the 0.5 threshold, the case escalates to a human.
- The customer gets a fixed template message.

So the system degrades to "everything goes to a person". This is intentional.

---

## 10. Everyday commands

| Task | Command |
|---|---|
| Run all tests | `python -m pytest -q` |
| Run one test file | `python -m pytest tests/unit/test_guardrails.py -q` |
| Lint | `ruff check .` |
| Offline evaluation (no API calls) | `python -m tests.agent_evaluation.run_eval --llm oracle` |
| Real-model evaluation (80 to 100 Gemini calls) | `python -m tests.agent_evaluation.run_eval --llm gemini` |
| Reset the database | `python -m scripts.init_db --drop` |
| Rebuild the FAISS index | `POST /documents/rebuild-index` as admin |

---

## 11. Where things live on disk

```
data/documents/<document_id>/v<version>.<ext>   uploaded policy files
data/attachments/<grievance_id>/<uuid>.<ext>    customer attachments
data/faiss_indexes/index.faiss                  the vector index
```

These folders are git-ignored except for `.gitkeep`. Deleting `index.faiss` is recoverable: call `rebuild-index` and the vectors are recomputed from the chunk text stored in MongoDB.

---

## 12. Checklist: "is my setup healthy?"

- [ ] `python -m scripts.init_db` ends with `database_ready`
- [ ] `/health` returns ok
- [ ] You can log in at http://localhost:8501
- [ ] A document upload reaches status `active` with a chunk count above 0
- [ ] A document search returns citations
- [ ] A submitted grievance produces either a pending approval or an escalation within about a minute
- [ ] `python -m pytest -q` passes (the integration tests skip themselves if MongoDB is unreachable)

Next: `02_TUTORIAL_HOW_IT_WORKS.md`.
