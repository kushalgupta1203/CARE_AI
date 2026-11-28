# 04 - Tech Stack Deep Dive

Every technology used in CARE AI: what it is, why it is here, how this project uses it, and where to look in the code. Ends with the complete configuration reference.

---

## 1. Python 3.12

Features used: `StrEnum`, `datetime.UTC`, union types with `|`, `from __future__ import annotations`, dataclasses, `Protocol` for structural typing, `TypedDict` for graph state.

---

## 2. FastAPI (backend web framework)

- **What it gives you:** routing, dependency injection, request validation through Pydantic, automatic OpenAPI docs at `/docs`.
- **How it is used:**
  - Routers per area in `backend/api/`.
  - Dependencies: `get_db`, `get_current_user`, `require_role(...)` (`core/dependencies.py`). `CurrentUser` and `DbDep` are `Annotated` aliases.
  - `BackgroundTasks` runs the AI workflow after the response is sent.
  - A global exception handler maps domain errors to status codes.
  - An HTTP middleware adds a request id, logs, and records metrics.
  - `lifespan` pings MongoDB and provisions collections at startup.
- **Study:** dependency injection, `Depends`, `Annotated`, response models, middleware, lifespan events.

## 3. Pydantic v2 and pydantic-settings

- Models for request and response bodies (`backend/models/`), structured LLM outputs (`agents/schemas.py`), and settings (`core/config.py`).
- `Field(ge=0, le=1)` bounds confidence scores; `Literal` types restrict categories and actions so the LLM cannot return values outside the allowed set.
- `SecretStr` hides secrets. `AliasChoices` lets two environment names map to one setting.
- `EmailStr` needs `email-validator`.
- **Study:** validators, `model_validate`, `model_dump`, settings sources.

## 4. MongoDB and PyMongo

- Document database. One database, 11 collections plus LangGraph's two.
- **JSON Schema validators** enforce shape at the database level (`database/schema.py`).
- **Indexes** (`database/indexes.py`): unique keys, TTL (refresh tokens), partial unique indexes (idempotency key; one active workflow per grievance).
- **Atomic operators:** `find_one_and_update` with a state filter is used wherever concurrent changes are possible.
- **Aggregation pipeline:** analytics (`$group`, `$avg`, `$unwind`, `$cond`).
- No transactions (standalone). `mongodb.supports_transactions()` detects replica sets.
- **Study:** indexes and query planning, partial indexes, TTL, aggregation, `ReturnDocument`, schema validation.

## 5. Authentication libraries

| Library | Use |
|---|---|
| PyJWT | Encode and decode access tokens |
| pwdlib[argon2] | Argon2id hashing (`PasswordHash.recommended()`) |
| cryptography | Backend for JWT crypto |

Access token claims: `sub` (user id), `role`, `type=access`, `iss=care-ai`, `jti`, `iat`, `exp`. HS256 with a symmetric secret.

**Study:** JWT structure and pitfalls (algorithm confusion, expiry, revocation), refresh rotation, why Argon2 over bcrypt/SHA.

## 6. LangGraph (workflow orchestration)

- A **StateGraph** over a typed state dict. Nodes are functions returning partial state updates. Edges can be fixed or conditional.
- **Checkpointing** with `langgraph-checkpoint-mongodb` (`MongoDBSaver`): every step is saved under a `thread_id`.
- **Interrupt / resume:** `interrupt(payload)` pauses; `Command(resume=value)` continues. This is how human approval works.
- **Reducer:** `Annotated[list, operator.add]` on `trace` merges lists from nodes.
- In this project: `workflows/grievance_graph.py`, `nodes.py`, `edges.py`, `state.py`, `checkpoints.py`.
- **Gotcha:** a resumed node restarts from the top. Keep side effects out of the node that calls `interrupt`.
- **Study:** StateGraph, conditional edges, checkpointers, interrupts, thread ids.

## 7. LangChain (LLM abstraction)

- `langchain-core`: message types (`SystemMessage`, `HumanMessage`), `BaseChatModel`, `with_structured_output`.
- `langchain-google-genai`: `ChatGoogleGenerativeAI` for Gemini.
- `langchain-text-splitters`, `langchain-community`, `langchain-huggingface` are installed; the project uses its own chunker and `sentence-transformers` directly.
- **Study:** structured output, chat model interface, callbacks (used for LangSmith tracing).

## 8. Google Gemini (default LLM)

- Model: `gemini-3.1-flash-lite` (verified with this project's key). `gemini-2.5-flash` was not available to this key; `gemini-3.5-flash` and `3.6-flash` hit quota.
- Temperature 0.2, request timeout 60 s, SDK retries off.
- Free-tier quotas can throttle a full evaluation run (80 to 100 calls).
- **Switching providers:** set `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL`, optional `LLM_MODEL`, and `pip install langchain-ollama`. Nothing else changes.

## 9. Tenacity and json-repair

- `tenacity`: retry policy for LLM calls (exponential backoff) and tool calls (`wait_fixed(0.2)`, 2 attempts on `PyMongoError`).
- `json-repair`: fixes broken JSON when the model returns text instead of structured output.

## 10. RAG stack

| Part | Library | File |
|---|---|---|
| Text extraction | pypdf, python-docx, pandas, openpyxl | `rag/ingestion.py` |
| Chunking | custom | `rag/chunking.py` |
| Embeddings | sentence-transformers (`all-MiniLM-L6-v2`, 384 dim) | `rag/embeddings.py` |
| Vector index | faiss-cpu (`IndexIDMap2(IndexFlatIP)`) | `rag/vector_store.py` |
| Search | custom: filter, threshold, citations | `rag/retrieval.py` |

Concepts:
- **Embedding:** a text becomes a vector; similar meaning gives nearby vectors.
- **Normalised vectors plus inner product = cosine similarity.** Scores range up to 1.
- **`RAG_MIN_SCORE=0.40`** was measured against the real MiniLM model. Below it, evidence is "insufficient".
- **IDMap2:** lets you store your own integer ids and remove vectors by id, which is needed for versioning and deletion.
- **`HashEmbedder`:** a fake embedder based on word hashing, used in tests and offline evaluation. Its scores are not meaningful for quality.
- PyMuPDF (`fitz`) is used only by a test that builds a real PDF. python-pptx, beautifulsoup4 and lxml are in `requirements.txt` but no code imports them.

**Study:** embeddings, cosine similarity, chunk size trade-offs, flat versus approximate indexes (IVF, HNSW), hybrid search, reranking, retrieval metrics (precision, recall).

## 11. Guardrails

- The package `guardrails-ai` is installed but the project implements its guardrails with its own regex and rule code (`backend/guardrails/`). Treat the dependency as unused for now.
- Techniques: Unicode NFKC normalisation, zero-width stripping, pattern lists, delimiter isolation, canary strings for prompt-leak detection, allow-lists.
- **Study:** OWASP Top 10 for LLM applications (prompt injection, insecure output handling, excessive agency).

## 12. Observability stack

| Tool | Role | Config |
|---|---|---|
| structlog | Structured logs, redaction | `LOG_LEVEL`, `LOG_JSON` |
| prometheus-client | Metrics on a private registry | `/admin/metrics` |
| LangSmith | LLM run traces with redaction | `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` |
| OpenTelemetry | FastAPI spans | `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` |

LangSmith is attached per run as a callback, not through global environment variables, so it is truly off unless enabled.

## 13. Streamlit (frontend)

- Multi-page app using `st.navigation` and `st.Page`. Pages differ by role (`frontend/app.py`).
- Login state in `st.session_state` (tokens, user). A tab reload clears it, which logs the user out.
- `frontend/utils/api.py` wraps `requests`, attaches the bearer token, refreshes once on 401, and raises `ApiError` with a readable message.
- `safe(...)` shows API errors in the page instead of crashing.
- Imports like `from utils import api` work because Streamlit runs from `frontend/`. If you import these modules from elsewhere, adjust the path.
- **Study:** session state, reruns, forms, `st.navigation`.

## 14. Testing and quality

| Tool | Use |
|---|---|
| pytest, pytest-asyncio, pytest-mock, pytest-cov | Test runner and helpers (`pytest.ini`: `testpaths=tests`, `pythonpath=.`) |
| FastAPI `TestClient` | In-process API tests |
| `FakeLLM` (`tests/fakes.py`) | Scripted LLM answers per schema |
| `HashEmbedder` | Fast fake embeddings |
| ruff, black, mypy | Lint, format, types (`ruff` is the one the project runs; its cache is in `.ruff_cache`) |

## 15. Other dependencies (short)

`uvicorn[standard]` (ASGI server), `python-multipart` (file uploads), `httpx` (TestClient dependency), `requests` (frontend HTTP), `aiofiles` and `orjson` (installed, not imported), `numpy` (vectors), `pandas` (CSV/XLSX), `python-dotenv`, `jupyter` and `ipykernel` (notebooks, unused by the app).

---

## 16. Configuration reference (`.env`)

All defined in `backend/core/config.py`. Defaults shown.

### Database
| Variable | Default | Notes |
|---|---|---|
| `MONGO_URI` (or `MONGODB_URI`) | `mongodb://localhost:27017` | Must start with `mongodb://` or `mongodb+srv://`. Surrounding quotes are stripped. |
| `DB_NAME` | `care_ai` | |

### Auth
| Variable | Default | Notes |
|---|---|---|
| `JWT_SECRET` | empty | 32+ characters required |
| `JWT_ALGORITHM` | `HS256` | |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 30 | |
| `REFRESH_TOKEN_EXPIRE_DAYS` | 7 | |

### LLM
| Variable | Default | Notes |
|---|---|---|
| `LLM_PROVIDER` | `gemini` | `gemini` or `ollama` |
| `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | empty | |
| `LLM_MODEL` | empty | Empty means provider default |
| `LLM_TEMPERATURE` | 0.2 | |
| `LLM_MAX_RETRIES` | 3 | Attempts per call |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | |

### RAG
| Variable | Default | Notes |
|---|---|---|
| `EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Changing it requires `rebuild-index` (the store resets itself if the dimension differs) |
| `CHUNK_SIZE` | 800 | characters |
| `CHUNK_OVERLAP` | 120 | must be smaller than the size |
| `RAG_TOP_K` | 4 | |
| `RAG_MIN_SCORE` | 0.40 | |

### Agent limits
| Variable | Default |
|---|---|
| `REFUND_AUTO_LIMIT` | 100 |
| `MAX_AGENT_ITERATIONS` | 15 |
| `MAX_LLM_CALLS_PER_WORKFLOW` | 20 |
| `WORKFLOW_TIMEOUT_SECONDS` | 120 |
| `TOKEN_BUDGET` | 50000 |
| `AUTO_RUN_WORKFLOW` | true |

### Uploads
| Variable | Default |
|---|---|
| `MAX_FILE_SIZE_MB` | 10 |

### Observability
| Variable | Default |
|---|---|
| `LOG_LEVEL` | INFO |
| `LOG_JSON` | false |
| `LANGSMITH_TRACING` | false |
| `LANGSMITH_API_KEY` | empty |
| `LANGSMITH_PROJECT` | care-ai |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | empty (disabled) |

### Frontend only
| Variable | Default |
|---|---|
| `CARE_API_URL` | `http://localhost:8000` |

### Paths (not environment variables)
`documents_dir`, `attachments_dir`, `faiss_dir` are fixed under `data/` in `Settings`. Tests override them on the settings object.

Next: `05_PROBLEMS_AND_DECISIONS.md`.
