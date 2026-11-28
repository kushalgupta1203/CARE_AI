# 15 - Where the Agentic AI Is Used

A plain-language explanation of which parts of CARE AI are "agentic AI" and which are ordinary code.
For the full design see `02_TUTORIAL_HOW_IT_WORKS.md` and `03_SYSTEM_DESIGN_AND_ARCHITECTURE.md`.

---

## 1. Short answer

The agentic AI is the workflow that runs after a grievance is submitted. It is a **LangGraph graph of
specialised agents**. Each agent has one job and a limited set of tools. The graph chooses the next
agent from the results of the previous one, and it stops to wait for a human before anything is executed.

Everything else is normal backend code with no LLM: login, tickets, status rules, SLA dates,
assignment, file upload, analytics, audit log.

| Part of the system | Agentic AI? |
|---|---|
| Login, roles, JWT, refresh tokens | No |
| Ticket CRUD, status transitions, SLA, assignment | No |
| Document upload and chunking | No |
| Document search (FAISS + MiniLM embeddings) | Tool used by an agent (RAG) |
| **Intake to compliance to communication workflow** | **Yes** |
| Human approve / reject gate | Part of the agentic flow (human in the loop) |
| Analytics, audit log | No (they report on the agents) |

---

## 2. What "agentic" means here

A single LLM call would read a complaint and write an answer. CARE AI instead splits the work:

- **Several agents**, each with one task (classify, investigate, retrieve policy, propose, review, check).
- **Routing**: the next step depends on the result. Missing information, a prompt-injection attempt,
  low confidence or an error each lead to a different path.
- **Tools**: agents call functions (customer history, order lookup, policy search). Each agent has an
  allow-list. Some tools are forbidden for every agent.
- **Self-checking**: a reflection agent critiques the proposal, then a compliance agent checks it
  against policy.
- **State and memory**: MongoDB checkpoints the workflow so it can pause and resume.
- **Human in the loop**: the workflow stops and waits for a support agent or admin.
- **Limits**: caps on iterations, LLM calls, tokens and time stop runaway behaviour.

---

## 3. The agents and what each does

| # | Agent (graph node) | Uses LLM? | Job | Typical outcome |
|---|---|---|---|---|
| 1 | **Intake** (`intake`) | Yes | Checks the complaint has enough detail and writes a short summary. | Complete, or "ask the customer for more" |
| 2 | **Classification** (`classification`) | Yes | Category, severity, priority, confidence. | e.g. `billing`, `major`, `high` |
| 3 | **Investigation** (`investigation`) | Rules + tools | Reads customer history, order reference, past tickets. | Context for later steps |
| 4 | **Knowledge / RAG** (`knowledge`) | Search, no generation | Searches policy documents in FAISS. Returns cited chunks, or "no answer" if the best score is under 0.40. | Citations such as Refund Policy v1 |
| 5 | **Resolution** (`resolution`) | Yes | Proposes an action (refund, replace, apologise, escalate...) based on the policy evidence. | A proposal with a policy basis |
| 6 | **Reflection** (`reflection`) | Yes | Critiques the proposal. If it finds a problem it writes one revised proposal that replaces the original (single pass, no loop). Compliance then checks the final version. | Proposal accepted or revised once |
| 7 | **Compliance** (`compliance`) | Rules first, then LLM | Deterministic policy checks that the LLM cannot override, plus an LLM review. Refunds above `REFUND_AUTO_LIMIT` require an admin. | Passed, failed, or needs admin |
| 8 | **Approval gate** (`request_approval`, `await_approval`) | No | Pauses the workflow. A human approves or rejects. | `awaiting_approval` |
| 9 | **Communication** (`notify_*`) | Yes | Writes the customer message for resolved, rejected, escalated or "need info". Output is checked by guardrails. | Message on the ticket |
| 10 | **Escalation** (`escalate`) | Rules | Hands the case to a human whenever something fails or looks risky. | Outcome `escalated` |

The `execute` node runs only after approval. In this build "execute" records the approved resolution
on the grievance. No money moves because no payment system exists.

---

## 4. The flow in one picture

```
Customer submits grievance
        |
        v
   intake  (input guardrail runs first)
        |
        +-- prompt injection / risk flag --> escalate (no LLM call at all)
        +-- incomplete --> ask_info --> message to customer
        |
        v
   classification
        |
        +-- critical severity / low confidence --> escalate
        v
   investigation  (tools: history, order)
        v
   knowledge      (RAG: FAISS policy search, citations)
        v
   resolution     (proposal; action "escalate" goes to escalate)
        v
   reflection     (self-critique)
        v
   compliance     (rules + LLM review)
        |
        +-- failed / risky --> escalate --> message to customer
        |
        v
   request_approval --> WAIT for human (graph interrupt)
        |
        +-- approve --> execute --> message "resolved"
        +-- reject  --> reject  --> message "rejected"
```

Any node that errors, times out or exceeds a limit routes to `escalate`.

---

## 5. Guardrails around the agents

| Guardrail | What it does |
|---|---|
| Input check | Detects prompt injection (with text normalisation). Flagged text never reaches an LLM. |
| Output check | Blocks prompt leaks, abusive language, guarantees, invented amounts, unexpected emails, invented timeframes. |
| Tool allow-list | Each agent can call only its own tools. |
| Policy validator | Fixed rules the LLM cannot override. |
| Human approval | Nothing is executed without an authenticated support agent or admin. The approver is re-checked in the database. |
| Budget | Limits on iterations (15), LLM calls (20), tokens (50,000) and time (120 s). |
| Idempotency | A workflow cannot run twice for the same grievance at the same time. |

---

## 6. Where to see it in the running app

| You want to see | Go to |
|---|---|
| Classification, proposal, citations, compliance result | Support login, Ticket queue, open a ticket, **AI review** tab |
| Each agent step with timing and LLM call count | Same tab, expander **Workflow steps** |
| Waiting-for-human items | Support login, **AI approvals** |
| Per-agent performance | Support or admin, **Analytics** |
| Who did what | Admin login, **Audit log** |

---

## 7. Where it lives in the code

| Path | Contents |
|---|---|
| `backend/workflows/grievance_graph.py` | The graph: nodes and conditional edges |
| `backend/workflows/edges.py` | Routing rules after each node |
| `backend/workflows/nodes.py` | How each node runs and records its trace |
| `backend/agents/*_agent.py` | The agents themselves |
| `backend/agents/llm_factory.py` | Gemini or Ollama model creation |
| `backend/agents/schemas.py` | Structured outputs the LLM must return |
| `backend/agents/budget.py` | Execution limits |
| `backend/services/agent_service.py` | Start, run, approve, resume |
| `backend/rag/` | Embeddings, FAISS index, retrieval |
| `tests/agent_evaluation/` | Labelled cases that measure agent quality |
