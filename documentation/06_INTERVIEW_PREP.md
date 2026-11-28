# 06 - Interview Preparation

How to present CARE AI, what to expect to be asked, and model answers grounded in this codebase. Use your own words; the point is to know the facts behind each answer.

---

## 1. The 30-second pitch

"CARE AI is a customer grievance system with a multi-agent AI engine. A customer files a complaint, and nine specialised agent steps running in a LangGraph workflow classify it, check the customer's history, retrieve the relevant company policy with FAISS, recommend a resolution with citations, and check it for compliance. The workflow then pauses for a human. Only an authenticated support agent or admin can approve, and refunds above a limit need an admin. Everything is logged, traced and measured with an evaluation harness. It is built with FastAPI, MongoDB and Streamlit."

## 2. The 2-minute version

Add: (1) the design rule "agents recommend, humans decide", (2) the hybrid approach (rules plus LLM), (3) layered guardrails (input, isolation, tools, approval gate, output, policy rules), (4) an honest result: "my live evaluation showed 100% classification accuracy but only 36% routing accuracy, and I traced that to three concrete causes I documented."

The last point matters. Interviewers trust a candidate who knows where the system is weak.

---

## 3. Numbers to remember

| Fact | Value |
|---|---|
| Agents | 9 agent functions: intake, classification, investigation, knowledge, resolution, reflection, compliance, communication, escalation |
| Graph nodes | 17 (intake, classification, investigation, knowledge, resolution, reflection, compliance, request_approval, await_approval, execute, reject, escalate, ask_info, 4 notify nodes) |
| MongoDB collections | 11 plus 2 from LangGraph checkpointing |
| Tests | 186 passing |
| Live evaluation | 14 cases; classification 1.0, routing 0.357, resolution quality 1.0, compliance 0.6, injection block 1.0 |
| Average workflow | about 29 s, 3.4 LLM calls |
| Limits | 15 steps, 20 LLM calls, 50000 tokens, 120 s active time |
| Refund auto limit | 100 (above that, admin only) |
| Retrieval | MiniLM 384 dim, chunk 800/120, top-4, min cosine 0.40 |
| Access token | 30 minutes; refresh 7 days |
| SLA | critical 4 h, high 24 h, medium 72 h, low 120 h |

---

## 4. Likely questions and model answers

### Architecture

**Q: Walk me through what happens when a customer submits a complaint.**
The API validates and stores the ticket with a unique id and SLA date, then starts a background task. The task creates an execution record and runs the LangGraph. Intake checks for prompt injection and completeness. Classification assigns category, severity, priority and a confidence. Investigation reads history through guarded tools. Knowledge retrieves policy chunks. Resolution proposes one action using only those chunks. Reflection critiques it. Compliance runs deterministic rules, then an LLM review. If everything passes, the proposal is saved and the graph pauses on an interrupt. A staff member approves or rejects through the API; the graph resumes, records the resolution and drafts a guarded customer message.

**Q: Why LangGraph instead of just calling functions?**
Three needs: conditional routing, durable state, and pause/resume for human approval. LangGraph's checkpointer stores the state in MongoDB, so a workflow can wait days for approval and survive a restart. `interrupt()` and `Command(resume=...)` give pause and resume without custom code.

**Q: Why a modular monolith?**
One developer, one deployment, simple debugging. The modules have clean boundaries (routers, services, agents, tools, guardrails, rag), so a piece such as the workflow runner can be moved to a worker later.

**Q: Where does business logic live?**
In `services/`. Routers only validate, authorise and call a service. Agents and routers both call services, so rules like the status machine exist once.

### Agentic AI

**Q: Is this really agentic or just a pipeline?**
It is a graph with conditional routing, tool use, self-reflection, human-in-the-loop, memory of past tickets, and failure-aware control flow. It is less autonomous than a free-form tool-calling agent on purpose. The tool set is small, each agent has an allow-list, and risky actions need a human. I chose controlled agency because the domain involves money and customers.

**Q: What is reflection here?**
After the resolution agent proposes, a second LLM call critiques the proposal against the policy excerpts. If it finds a flaw and offers a revision, the revision replaces the proposal. It is a cheap self-check that catches unsupported amounts and wrong actions.

**Q: How do the agents share information?**
Through a typed shared state (`GrievanceState`). Each node returns a partial update. A reducer appends step logs. Context objects (database, LLM) are passed separately so they are not checkpointed.

**Q: What are short-term and long-term memory?**
Short-term is the workflow state and its checkpoints. Long-term is the customer's past grievances, read by the investigation agent through `get_customer_history`, which feeds repeat-issue and repeat-refund signals.

**Q: How do you prevent infinite loops or runaway cost?**
An `ExecutionBudget` in the state limits steps, LLM calls, tokens and active seconds. Retries count. On breach the node errors and the flow escalates. Escalation nodes are exempt from the step limit so a failed run still ends cleanly.

### Safety and guardrails

**Q: How do you handle prompt injection?**
Layered. Input is normalised (NFKC, zero-width removal) so obfuscation does not hide patterns. Regex rules catch instruction override, prompt exfiltration, role play, jailbreak words, chat-template tokens and "bypass approval" attempts. A flagged ticket is stored, but its text never reaches an LLM, and a human gets it. Non-flagged text is wrapped in delimiter tags with a notice that it is untrusted data. On output, a canary string detects prompt leaks. And even a successful injection cannot do harm, because tools are allow-listed and execution needs a human.
Honest limit: regex rules catch known patterns, not every novel attack. The structural defences (no powerful tools, human approval) are what make the system safe.

**Q: How do you stop the LLM from inventing policy or amounts?**
Retrieval comes first. If nothing meets the relevance threshold, the resolution is a fixed escalation with no LLM call. Citations are copied from retrieval. Customer messages are checked: any money amount must equal the approved one, no promises, no invented timeframes, no unexpected emails.

**Q: Why not trust the LLM compliance review alone?**
LLMs vary between runs and can be persuaded. The deterministic validator is authoritative. The LLM review can only add objections.

**Q: How do you guarantee nothing is executed without approval?**
Three places. No agent tool performs state changes (forbidden list and allow-lists). The `execute` node calls `require_human_approval`, which needs a decision of "approved" from a staff role. And it re-reads the approver from the database to confirm they are active with the same role, so a forged resume payload would fail.

### RAG

**Q: Explain your RAG pipeline.**
Upload, validate file signature, extract text per format, clean, chunk with overlap without crossing pages, embed with MiniLM, store chunk text and metadata in MongoDB, store vectors in FAISS under the same id. At query time embed the query, search FAISS, join with MongoDB for filters, apply a cosine threshold, return top-k with citations or a "no sufficient evidence" result.

**Q: Why FAISS and MongoDB together?**
FAISS stores vectors and integer ids only. MongoDB stores text, versions, roles and metadata, and is the source of truth. Losing the index file is recoverable by re-embedding stored chunks.

**Q: How do you handle document updates?**
Same title means a new version. The new version is indexed first, then the old version's chunks are removed from the index and the old document is archived, so retrieval only sees current policy.

**Q: How did you choose the 0.40 threshold?**
Measured on the real model with the sample corpus: relevant chunks scored above it and unrelated queries below. It is not universal. A different corpus or embedding model needs re-measuring. One case (`wrong_item`) scored 0.337 and was missed, which shows the trade-off.

**Q: How would you improve retrieval?**
Hybrid BM25 plus vectors, a cross-encoder reranker, query rewriting, smaller topic-focused chunks, and a labelled retrieval set to measure each change.

### Data and consistency

**Q: How do you avoid duplicate work without transactions?**
Unique partial indexes act as locks (one active execution per grievance). Updates filter on the expected current state, so a race loses cleanly with a 409. Idempotency keys on run requests. Side-effect nodes check whether the effect already happened.

**Q: What happens if the server dies during a workflow?**
Checkpoints survive, but nothing resumes them automatically, and the execution remains `running`, which blocks new runs. That is a known gap. The fix is a reaper job that fails stale executions, or moving to a durable worker queue.

**Q: Why MongoDB?**
Grievances, executions and traces are nested documents with changing shapes. Aggregations cover the analytics. JSON Schema validators give structure where it matters. LangGraph has a first-party MongoDB checkpointer.

### Security

**Q: How is authentication designed?**
Argon2id password hashes, short-lived JWT access tokens, opaque rotating refresh tokens stored as hashes. Reuse of a refresh token revokes all sessions for that user. Roles are read from the database on every request. Login errors are generic and timing is equalised.

**Q: How do you prevent IDOR (insecure direct object reference)?**
Customers query with `customer_id` filters and get 404 for foreign tickets. Staff routes use `require_role`. Attachments are looked up by both grievance id and attachment id.

**Q: What would you add before production?**
Rate limiting, HTTPS, CORS policy, secret management, a worker queue, a stale-run reaper, dependency pinning, backups, alerting on the Prometheus metrics, and PII handling review.

### Evaluation and testing

**Q: How do you test an LLM application?**
Four levels. Unit tests for pure logic (guardrails, chunking, security). Integration tests with a scripted fake LLM and a real MongoDB, which makes agent behaviour deterministic. End-to-end workflow tests including the pause and resume. A labelled evaluation set of 14 cases run through the real workflow with metrics: classification accuracy, routing accuracy, retrieval precision and recall, resolution quality, compliance rate, tool success, approval rate, injection block rate, time.

**Q: What does the oracle mode prove?**
That the wiring and metrics code work. The oracle answers from the labels, so it says nothing about model quality. The Gemini run does.

**Q: What did the evaluation reveal?**
Classification was perfect but routing was 36%. Three causes: refund proposals had amount 0 because no order data exists; safety and legal complaints were judged "incomplete" by intake before escalation rules could apply; and one policy was missed by retrieval. I documented fixes in order of value, and then implemented the first two: the approver now enters the refund amount, and a deterministic safety/legal/fraud pre-check escalates before the completeness check. I have not re-run the live evaluation since, so I would not quote new numbers until I do.

### Trade-offs and reflection

**Q: What would you do differently?**
Add order data from day one. Run safety checks before completeness. Put the workflow on a queue from the start. Pin dependencies. Build the evaluation set earlier, because it found the real problems.

**Q: What are you most proud of?**
The structural safety design: even if the model is wrong or attacked, it can only recommend, and a human must approve with a verified identity. And the measurement discipline: an evaluation harness that told me the truth about weak spots.

**Q: What was hardest?**
Making the human-in-the-loop correct: a resumed LangGraph node re-runs from its start, so side effects had to move out of the interrupt node, and every side effect had to be idempotent.

---

## 5. Whiteboard drills

Practise drawing these from memory in under two minutes each:
1. The layer diagram (frontend, API, services, workflow, agents, MongoDB/FAISS/LLM).
2. The workflow graph with escalation edges.
3. The upload-to-retrieval RAG flow.
4. The approval sequence: request_approval, interrupt, decision API, claim, resume, execute.
5. The status machine.

## 6. Demo script (5 minutes)

1. Show uploaded policies and a search with citations.
2. Submit a good complaint as a customer; show the ticket.
3. As staff, open the AI review: classification, confidence, citations, compliance result, step trace with timings.
4. Approve; show the customer message and `resolved` status.
5. Submit a prompt-injection complaint; show it escalated with zero LLM calls.
6. Show the audit log and analytics.
7. Show the evaluation report and explain two weak spots honestly.

## 7. Behavioural framing (STAR)

- **Situation:** Customer support teams are overloaded, and fully automated refunds are risky.
- **Task:** Build a system that speeds up resolution without giving up control.
- **Action:** Designed recommend-then-approve workflow, deterministic guardrails, retrieval with citations, an evaluation harness.
- **Result:** 186 tests, a measurable evaluation, a documented list of defects with fixes.

Next: `07_MCP_API_REFERENCE.md`.
