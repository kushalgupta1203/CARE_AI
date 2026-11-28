# CARE AI Documentation Index

CARE AI is an agentic customer grievance system: FastAPI, LangGraph multi-agent workflow, MongoDB, FAISS retrieval, Streamlit UI. AI recommends; a human approves.

Generated from the code as of 2026-11-27. When code and documents disagree, the code is right. Please fix the document.

## Read in this order

| # | File | Answers |
|---|---|---|
| 01 | `01_GETTING_STARTED.md` | How do I install, configure, start and verify it? |
| 02 | `02_TUTORIAL_HOW_IT_WORKS.md` | What happens to a complaint from submit to resolution, and why? |
| 03 | `03_SYSTEM_DESIGN_AND_ARCHITECTURE.md` | How is it structured? Data model, consistency, security |
| 04 | `04_TECH_STACK_DEEP_DIVE.md` | What does each technology do here? Full `.env` reference |
| 05 | `05_PROBLEMS_AND_DECISIONS.md` | What is broken or weak, and why were things built this way? |
| 06 | `06_INTERVIEW_PREP.md` | How do I present and defend this project? |
| 07 | `07_MCP_API_REFERENCE.md` | Every endpoint and agent tool (the project has no MCP server; see note in file) |
| 08 | `08_TESTING_OPERATIONS_TROUBLESHOOTING.md` | Tests, evaluation, operations, fixing problems |
| 09 | `09_PROJECT_SUMMARY.md` | One-page status, numbers, roadmap |
| 10 | `10_STUDY_ROADMAP.md` | What to study, in what order, with exercises |
| 11 | `11_CODE_MAP.md` | Where is everything, and where do I change X? |
| 12 | `12_CUSTOMER_GUIDE.md` | Customer view: what they see, can do, cannot do, and test scenarios |
| 13 | `13_ADMIN_GUIDE.md` | Admin view: setup, users, documents, audit, limits, and test scenarios |
| 14 | `14_SUPPORT_AGENT_GUIDE.md` | Support agent view: queue, AI review, approvals, and test scenarios |
| 15 | `15_WHERE_AGENTIC_AI_IS_USED.md` | Which parts are agentic AI, what each agent does, the flow and guardrails |
| 16 | `16_DEMO_WALKTHROUGH.md` | Demo database and accounts, start commands, and a step-by-step script for all three interfaces |
| - | `QUICK_REFERENCE.txt` | Cheat sheet for commands, limits and rules |

Older planning documents in this folder: `CARE_AI_Application_Scope.txt` (what was intended), `CARE_AI_IDE_Build_Prompt.txt` (the build brief), `CARE_AI_Build_Status.txt` (done versus pending).

## Pick by goal

| I want to... | Start with |
|---|---|
| Test as a customer / support agent / admin | 12 / 14 / 13 |
| Run the app now | 01 |
| Demo it | 01 section 8, 06 section 6 |
| Understand the AI flow | 02 sections 4 to 7 |
| Prepare for an interview | 06, then 05, then 03 |
| Fix a bug | 08 section 6 and 7, 11 |
| Add a feature | 11 section 5, 03 |
| Learn the underlying topics | 10 |
| Call the API from a script | 07 |
