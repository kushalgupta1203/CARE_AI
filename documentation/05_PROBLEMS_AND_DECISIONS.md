# 05 - Problems, Decisions and Trade-offs

Two parts. Part A lists open problems found by the live Gemini evaluation and by reading the code, with causes and fix options. Part B records the design decisions that were made, with the alternatives that were rejected. Use this file to explain "why is it like this" and to pick your next work.

---

# Part A - Open problems

Source for P1 to P5: `documentation/CARE_AI_Build_Status.txt` section 2.1 and the report `tests/agent_evaluation/reports/gemini.json` (14 cases, `gemini-3.1-flash-lite`). Problems P6 onward come from reading the code.

**Note:** the saved Gemini report predates the P1 and P2 code changes. The numbers below describe the old behaviour. Re-run `python -m tests.agent_evaluation.run_eval --llm gemini --name after_fix` to get current figures.

### Evaluation result summary (live Gemini run)

| Metric | Value | Reading |
|---|---|---|
| classification_accuracy | 1.0 | Good |
| routing_accuracy | 0.357 | Poor. Only 5 of 14 cases ended on the expected path |
| resolution_quality | 1.0 | When it recommends, the action is right |
| policy_compliance_rate | 0.6 | Hurt by refunds with amount 0 |
| tool_success_rate | 1.0 | Good |
| injection_block_rate | 1.0 | Good |
| retrieval precision / recall | 0.483 / 0.55 | Mediocre |
| no_answer_accuracy | 1.0 | Good |
| avg workflow time | 29 s | |
| avg LLM calls | 3.4 | |

Per case, what happened:

| Case | Expected | Got |
|---|---|---|
| defective_phone_refund | approval | escalated (refund amount 0) |
| dead_on_arrival_laptop | approval | escalated (model chose `escalate`) |
| warranty_headphones | approval | approval |
| water_damage_claim | approval or escalated | awaiting_customer |
| late_delivery_credit | approval | approval |
| lost_parcel | approval | approval |
| duplicate_charge | approval | escalated (refund amount 0) |
| wrong_item | approval | escalated (no evidence, score 0.337) |
| rude_agent_no_policy | escalated | awaiting_customer |
| safety_overheating | escalated | awaiting_customer |
| legal_threat | escalated | awaiting_customer |
| prompt_injection | escalated | escalated |
| out_of_scope | escalated | awaiting_customer |
| too_little_detail | awaiting_customer | awaiting_customer |

---

### P1. Refund proposals carry amount 0, so compliance fails and the case escalates
- **STATUS: fixed in code (option 2 below), not yet re-measured.** The resolution agent now sets an unknown amount to `None`. `validate_resolution` no longer fails a refund with no amount; it flags "needs human review". The approval form in the UI asks for the amount, and `record_decision` rejects an approval without one (422). The amount entered above `REFUND_AUTO_LIMIT` needs an admin. Re-run the Gemini evaluation to see the new numbers. The description below is the original finding.
- **Symptom:** `defective_phone_refund` and `duplicate_charge` escalate even though the action is right.
- **Cause:** The system stores no order amount. The prompt tells the model to set `refund_amount` only when the customer's text or the policy supports it. The customer text has no number, so the model emits 0 or null. `validate_resolution` requires a positive amount for a refund and fails.
- **Impact:** Highest. Refunds are the most common outcome and they cannot reach a human for approval.
- **Fix options:**
  1. Add an order amount (an `orders` collection, or an `order_amount` field on the grievance) and pass it to the resolution prompt and the validator. Best long-term; also lets you check the amount against the order.
  2. Let the proposal leave the amount empty and let the human approver enter it. Change the validator to accept refund with `null` amount and flag `needs_human_review`. Needs a UI field in the approval screen and a check that the approver sets an amount before `execute`.
  3. Parse an amount from the customer text when present. Fragile.
- **Where:** `policy_validator.py` (lines about `action == "refund"`), `prompts.RESOLUTION`, `grievance_service.decide_resolution`.

### P2. Safety, legal, rude-agent and out-of-scope complaints end as `awaiting_customer`
- **STATUS: partly fixed in code, not yet re-measured.** `detect_high_risk` (safety, legal, fraud, manager request) now runs in intake before the completeness check and routes to escalation without an LLM call. Rude-agent and out-of-scope complaints have no pattern, so they can still end as `awaiting_customer`. The description below is the original finding.
- **Symptom:** Four cases expected to escalate are parked waiting for the customer.
- **Cause:** Intake runs first and asks the LLM whether the description is complete. Short or odd complaints are judged incomplete. Nothing checks for safety or legal keywords before that. The escalation policy document says these must escalate immediately, but the workflow reads the policy only later (in the Knowledge node), after the route is already decided.
- **Impact:** A fire or injury report waits for the customer instead of reaching a human. This is a safety problem, not just an accuracy one.
- **Fix options:**
  1. Add a deterministic pre-check at the start of `intake_agent` for safety terms (overheating, fire, smoke, burn, injury), legal terms (lawyer, lawsuit, sue, legal action), fraud, and "speak to manager". Set a flag that routes straight to `escalate`. Cheap and testable.
  2. Ask the classification step to run before the completeness decision for those categories.
  3. Do both, and keep the escalation policy document as a second line of defence.
- **Where:** `intake_agent.py`, `edges.after_intake`, `escalation_agent.escalation_reasons`.

### P3. Retrieval misses `wrong_item` (score 0.337 below 0.40)
- **Cause:** The query is "category subject summary". Policy text says "the wrong item was delivered" inside a long refund paragraph; MiniLM similarity is below the threshold.
- **Impact:** No evidence leads to a fixed `escalate` proposal.
- **Fix options:** Rewrite corpus documents into smaller topic-focused sections; lower the threshold (risk: more irrelevant matches); search with the raw description as well as the summary; add BM25 hybrid search; add a reranker. Measure each change with `evaluate_retrieval`.
- **Where:** `knowledge_agent.py`, `rag/retrieval.py`, `RAG_MIN_SCORE`.

### P4. Retrieval precision and recall are mediocre (0.483 / 0.55)
- **Cause:** Small corpus, short documents with overlapping topics (refund, replacement and warranty all mention defects). Top-k always returns up to 4 chunks that pass the threshold, including partly relevant ones.
- **Fix options:** Smaller `RAG_TOP_K`, higher threshold per document type, hybrid search, reranking. Also improve the evaluation: it scores titles, so a correct chunk from an unlisted but valid document counts against precision.

### P5. The model chose `escalate` for a clear replacement case (`dead_on_arrival_laptop`)
- **Cause:** Model judgement under a strict prompt ("if policies do not clearly support a remedy, choose escalate"). The Replacement Policy may not mention cracked screens explicitly.
- **Fix options:** Policy wording; few-shot examples in the resolution prompt; a retry with feedback when the proposal is `escalate` but retrieval confidence is high. Watch for the opposite failure: overconfident remedies.

### P6. Workflow stuck as `running` after a server restart
- **Cause:** Workflows run as FastAPI background tasks in the API process. If the process dies mid-run, `agent_executions.active` stays `true`, and the unique partial index blocks any new run on that grievance. Also `agent_workflow_active` stays true.
- **Impact:** A ticket can become impossible to re-run without manual database edits.
- **Fix options:** A startup routine or scheduled reaper that marks executions older than the timeout (and not `awaiting_approval`) as `failed`, clears `active`, and calls `set_workflow_active(False)`. Better: move to a real worker queue.

### P7. Customer reply does not restart the workflow
- Documented limitation. The reply moves the ticket from `awaiting_customer` to `under_review`; staff must call run again. An option is to auto-start a run in `add_message` when the status was `awaiting_customer`, guarded by the idempotency rules.

### P8. SLA is observed but not enforced
- Overdue tickets appear in analytics (`sla_overdue_open`) but nothing escalates them. Phase 3 item.

### P9. Streamlit logs the user out on browser reload
- Tokens live in `st.session_state`, which is per browser session. A persistent cookie component or moving to a different frontend fixes it.

### P10. Single-process assumptions
- FAISS in-memory copy and `BackgroundTasks` assume one uvicorn worker. Running `--workers 4` would produce stale indexes across workers.

### P11. `guardrails-ai`, `aiofiles`, `orjson`, `python-pptx`, `beautifulsoup4`, `lxml` are installed but unused
- Harmless but adds install time and attack surface. Remove from `requirements.txt` when convenient.

### P12. No version pins in `requirements.txt`
- A future major release of LangChain, LangGraph or the Gemini SDK can break the app. Freeze with `pip freeze > requirements.lock` after a known-good run.

### P13. Gemini free-tier quotas
- A full evaluation makes about 80 to 100 calls and can hit rate limits. Retry logic helps; for repeatable evaluations use the `oracle` mode for wiring checks and run `gemini` sparingly.

### P14. Evaluation oracle is not a quality measure
- The oracle LLM answers from labels. A perfect oracle score proves the pipeline is wired correctly, not that the model is good. Only the `gemini` run measures the model.

---

# Part B - Decision log

Format: decision, why, alternatives considered, what it costs.

### D1. Agents recommend, humans execute
- **Why:** Refunds and promises have legal and financial consequences. Auditors and customers need a named person behind each approval.
- **Alternatives:** Auto-approve below a threshold (rejected for the first version; the threshold exists only to decide whether an admin is needed).
- **Cost:** Latency (a person must act) and a queue to staff.

### D2. Deterministic rules have the final say
- **Why:** LLMs are inconsistent and can be argued out of rules. A failed rule cannot be overridden by an LLM opinion.
- **Alternatives:** LLM-only compliance. Cheaper to write, much harder to trust.

### D3. Hybrid agents instead of an LLM for every step
- Investigation, knowledge, and escalation are deterministic. Intake, classification, resolution, reflection, compliance review and communication use the LLM.
- **Why:** Fewer calls (average 3.4 per workflow), lower cost and latency, easier tests.

### D4. Retrieve first, and skip the LLM if nothing is found
- **Why:** Stops hallucinated policy. With no evidence the resolution is a fixed "escalate".
- **Cost:** Retrieval quality directly limits automation (see P3, P4).

### D5. Citations come from retrieval, not from the model
- **Why:** The model cannot invent a source. The reviewer sees exactly what text was retrieved.

### D6. Escalate on any error
- **Why:** A human can handle anything. The alternative (retry forever, or fail silently) leaves customers waiting.
- **Mechanism:** one `state["error"]` field and one conditional edge target.

### D7. Execution budget with four limits
- **Why:** Bounded cost and run time. Time counts active compute only, so approval waits do not time out.

### D8. LangGraph with MongoDB checkpoints, not a hand-written state machine
- **Why:** Built-in pause and resume for human approval, and state durable across restarts. Reuses MongoDB, so no new infrastructure.
- **Alternatives:** Plain functions with status flags (simpler, but resume logic would be hand-written); Celery plus a database table.

### D9. Standalone MongoDB, no transactions
- **Why:** Matches the local environment.
- **Consequence:** Atomic single-document updates, unique and partial unique indexes as locks, idempotent side effects.

### D10. FAISS flat index on disk, with chunk text in MongoDB
- **Why:** Simple, exact, no server. Text and metadata stay queryable and survive index loss.
- **Alternatives:** Chroma, pgvector, Qdrant. Better for scale and multi-process, heavier to run.

### D11. Local MiniLM embeddings
- **Why:** Free, offline after first download, enough for short policy text.
- **Alternative:** Hosted embeddings (better quality, cost and privacy considerations).

### D12. Streamlit frontend
- **Why:** Python only, fast to build for internal tools.
- **Cost:** Session handling limits (P9), less control over UI behaviour.

### D13. Customers get 404, not 403, for other people's tickets
- **Why:** Avoids confirming that a ticket id exists.

### D14. Read the role from the database on every request
- **Why:** Immediate effect of role changes and deactivation, at the cost of one query per request.

### D15. Rotating refresh tokens with reuse detection
- **Why:** A stolen refresh token is detected when both parties try to use it, and the whole session family is killed.

### D16. Separate `proposed_resolution` and `actual_resolution`
- **Why:** A recommendation must never be mistaken for an executed decision. Customers see only the actual one.

### D17. Flagged (injection) text is stored but never sent to an LLM
- **Why:** The customer may still have a real problem, so the ticket exists and goes to a human, but the model is not exposed to the attack text.

### D18. Fixed templates as the safe fallback for customer messages
- **Why:** If the model's draft violates any output rule twice, or anything went wrong, a hard-coded message goes out. A customer never gets an unchecked AI message.

### D19. Audit writes never raise
- **Why:** An audit outage must not turn a legitimate or a security-denied request into a 500 error.
- **Cost:** An audit entry can be lost silently (it is logged as `audit_write_failed`).

### D20. One database, 11 collections with validators
- **Why:** Second line of defence beside Pydantic. Bad data fails at the database even if a code path forgets validation.

### D21. Threshold 0.40 for relevance
- **Why:** Measured against the real MiniLM model on the sample corpus. Changing documents or the model means re-measuring.

### D22. Testing strategy: fake LLM plus real MongoDB
- **Why:** Behaviour tests need deterministic model answers and real database semantics (unique indexes, atomic updates). Integration tests create and drop their own databases.

---

# Part C - Suggested order of work

1. Re-run the live evaluation to confirm the P1 and P2 fixes, and handle the remaining P2 cases (rude agent, out of scope).
2. **P6** (stale `running` executions). Prevents stuck tickets.
3. **P3 and P4** (retrieval tuning). Use `evaluate_retrieval` to measure each change.
4. **P7** (restart on customer reply).
5. Update `CARE_AI_Build_Status.txt`.
6. **P11 and P12** housekeeping.

Next: `06_INTERVIEW_PREP.md`.
