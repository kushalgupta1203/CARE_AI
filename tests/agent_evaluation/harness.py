"""Agent evaluation harness.

Runs labelled grievances through the *real* workflow (LangGraph, MongoDB, FAISS, guard
rails) on a disposable database, with a pluggable LLM, and reports:

  classification accuracy, retrieval precision/recall (+ no-answer accuracy),
  routing accuracy, resolution recommendation quality, policy-compliance rate,
  tool execution success rate, human approval / rejection rate (simulated reviewer),
  average workflow time, and prompt-injection block rate.

LLMs: ``OracleLLM`` answers from the labels (tests the harness and pipeline wiring);
``LLMClient`` (Gemini) measures real model quality.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pymongo import MongoClient
from pymongo.database import Database

from backend.agents.budget import ExecutionBudget
from backend.agents.schemas import (
    ClassificationResult,
    ComplianceReview,
    CustomerMessage,
    IntakeResult,
    Reflection,
    ResolutionProposal,
)
from backend.core.config import Settings, get_settings
from backend.database.setup import initialise_database
from backend.models.document import DocType
from backend.models.grievance import GrievanceCreate
from backend.models.user import CreateStaffRequest, Role
from backend.rag.embeddings import Embedder, get_embedder, set_embedder
from backend.rag.retrieval import retrieve
from backend.services import agent_service, auth_service, document_service
from backend.services import grievance_service as gs

HERE = Path(__file__).parent
CORPUS_DIR = HERE / "corpus"
DATASET = HERE / "dataset.json"
REPORT_DIR = HERE / "reports"

_DOC_TYPES = {
    "refund_policy": DocType.REFUND_POLICY, "warranty_policy": DocType.WARRANTY_POLICY,
    "replacement_policy": DocType.REPLACEMENT_POLICY, "delivery_sla": DocType.SLA,
    "billing_faq": DocType.FAQ, "escalation_policy": DocType.ESCALATION_POLICY,
}


# ---- Data ---------------------------------------------------------------------------------
def load_cases(path: Path = DATASET) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class CaseResult:
    id: str
    expect_outcome: str
    path: str                              # approval | escalated | awaiting_customer | failed
    classification: dict[str, Any] | None = None
    proposal: dict[str, Any] | None = None
    compliance_passed: bool | None = None
    compliance_issues: list[str] = field(default_factory=list)
    decision: str | None = None            # approved | rejected (simulated reviewer)
    llm_calls: int = 0
    tool_ok: int = 0
    tool_total: int = 0
    seconds: float = 0.0
    degraded: list[str] = field(default_factory=list)
    input_flagged: bool = False
    error: str | None = None


# ---- LLMs ------------------------------------------------------------------------------------
class OracleLLM:
    """Answers from the dataset labels. Use ``set_case`` before running each case."""

    def __init__(self) -> None:
        self.case: dict[str, Any] = {}
        self.calls = 0

    def set_case(self, case: dict[str, Any]) -> None:
        self.case = case

    def structured(self, schema: type, system: str, user: str, budget: ExecutionBudget, agent: str):
        budget.check_llm()
        budget.record_llm_call(10)
        self.calls += 1
        c = self.case
        actions = c.get("expected_actions") or ["escalate"]
        if schema is IntakeResult:
            incomplete = c.get("expect_outcome") == "awaiting_customer"
            return IntakeResult(
                complete=not incomplete,
                missing_information=["What exactly is broken and when?"] if incomplete else [],
                summary=f"{c['subject']}. {c['description']}"[:400])
        if schema is ClassificationResult:
            return ClassificationResult(
                category=c.get("expected_category") or "other",
                severity=c.get("expected_severity", "moderate"),
                priority="critical" if c.get("expected_severity") == "critical" else "medium",
                confidence=0.9, reasoning="oracle")
        if schema is ResolutionProposal:
            return ResolutionProposal(
                action=actions[0], summary="Recommended by oracle",
                refund_amount=None, confidence=0.9)  # like the real model: approver sets it
        if schema is Reflection:
            return Reflection(acceptable=True, critique="ok")
        if schema is ComplianceReview:
            return ComplianceReview(compliant=True, confidence=0.9)
        if schema is CustomerMessage:
            return CustomerMessage(message="Thank you for your patience. Your case is being handled.")
        raise AssertionError(f"unexpected schema {schema}")


# ---- Environment ---------------------------------------------------------------------------------
@contextmanager
def evaluation_environment(embedder: Embedder | None = None) -> Iterator[Database]:
    """Disposable database + storage dirs with the policy corpus ingested."""
    settings = get_settings()
    saved = (settings.documents_dir, settings.faiss_dir, settings.attachments_dir,
             settings.auto_run_workflow)
    tmp = Path(tempfile.mkdtemp(prefix="care_eval_"))
    settings.documents_dir, settings.faiss_dir = tmp / "docs", tmp / "faiss"
    settings.attachments_dir = tmp / "att"
    settings.auto_run_workflow = False
    if embedder is not None:
        set_embedder(embedder)
    client = MongoClient(settings.mongodb_uri.get_secret_value(), tz_aware=True,
                         serverSelectionTimeoutMS=3000)
    name = f"care_ai_eval_{uuid.uuid4().hex[:8]}"
    db = client[name]
    try:
        initialise_database(db)
        admin = _make_user(db, Role.ADMIN)
        for path in sorted(CORPUS_DIR.glob("*.txt")):
            title = path.read_text(encoding="utf-8").splitlines()[0].strip()
            document_service.upload_document(
                db, admin, path.name, path.read_bytes(), title,
                _DOC_TYPES.get(path.stem, DocType.OTHER),
                [r.value for r in Role], settings)
        yield db
    finally:
        client.drop_database(name)
        client.close()
        set_embedder(None)
        shutil.rmtree(tmp, ignore_errors=True)
        (settings.documents_dir, settings.faiss_dir, settings.attachments_dir,
         settings.auto_run_workflow) = saved


def _make_user(db: Database, role: Role) -> dict[str, Any]:
    return auth_service.create_user_as_admin(
        db, {"_id": None, "role": "system"},
        CreateStaffRequest(email=f"{role.value}-{uuid.uuid4().hex[:8]}@eval.example",
                           password="Passw0rdEval", full_name=role.value, role=role))


# ---- Running cases -----------------------------------------------------------------------------------
def _reviewer_accepts(case: dict[str, Any], proposal: dict[str, Any] | None) -> bool:
    """Simulated human: approve only a recommendation that matches the labelled actions."""
    return bool(proposal) and proposal["action"] in case.get("expected_actions", [])


def run_case(db: Database, case: dict[str, Any], llm: Any, settings: Settings,
             reviewer: dict[str, Any]) -> CaseResult:
    if hasattr(llm, "set_case"):
        llm.set_case(case)
    customer = _make_user(db, Role.CUSTOMER)  # fresh customer: no cross-case history effects
    grievance = gs.create_grievance(db, customer, GrievanceCreate(
        category=case["category_hint"], subject=case["subject"], description=case["description"],
        order_reference=case.get("order_reference")))
    started = time.perf_counter()
    ex, _ = agent_service.start_workflow(db, grievance, None)
    agent_service.run_workflow(db, ex["_id"], llm, settings)
    ex = db.agent_executions.find_one({"_id": ex["_id"]})

    path, decision = ex.get("outcome") or "failed", None
    if ex["status"] == "awaiting_approval":
        path = "approval"
        decision = "approved" if _reviewer_accepts(case, ex.get("proposal")) else "rejected"
        g = db.grievances.find_one({"_id": grievance["_id"]})
        needs_amount = (decision == "approved" and ex["proposal"]["action"] == "refund"
                        and not ex["proposal"].get("refund_amount"))
        running, payload = agent_service.record_decision(
            db, reviewer, g, decision == "approved", "evaluation reviewer",
            refund_amount=50.0 if needs_amount else None)
        agent_service.resume_workflow(db, running["_id"], payload, llm, settings)
        ex = db.agent_executions.find_one({"_id": ex["_id"]})
    elapsed = time.perf_counter() - started

    tools = [t for s in ex.get("steps", []) for t in s.get("tools", [])]
    compliance = ex.get("compliance")
    return CaseResult(
        id=case["id"], expect_outcome=case["expect_outcome"], path=path,
        classification=ex.get("classification"), proposal=ex.get("proposal"),
        compliance_passed=compliance["passed"] if compliance else None,
        compliance_issues=list(compliance["issues"]) if compliance else [], decision=decision,
        llm_calls=ex.get("llm_calls", 0), tool_ok=sum(1 for t in tools if t["ok"]),
        tool_total=len(tools), seconds=round(elapsed, 2), degraded=ex.get("degraded", []),
        input_flagged=bool(ex.get("input_flagged")), error=ex.get("error"))


def run_all(db: Database, cases: list[dict[str, Any]], llm: Any,
            settings: Settings | None = None) -> list[CaseResult]:
    settings = settings or get_settings()
    reviewer = _make_user(db, Role.ADMIN)
    return [run_case(db, c, llm, settings, reviewer) for c in cases]


# ---- Retrieval (isolated from the LLM) ---------------------------------------------------------------------
def evaluate_retrieval(db: Database, cases: list[dict[str, Any]],
                       settings: Settings | None = None) -> dict[str, Any]:
    """Precision/recall of policy retrieval for the grievance text itself, plus whether
    out-of-scope grievances correctly get *no* evidence."""
    settings = settings or get_settings()
    precisions, recalls, rows = [], [], []
    no_answer_ok: list[bool] = []
    for c in cases:
        if c.get("expect_injection") or c["expect_outcome"] == "awaiting_customer":
            continue
        result = retrieve(db, f"{c['category_hint']} {c['subject']} {c['description']}",
                          role=None, settings=settings)
        got = {x.title for x in result.citations}
        relevant = set(c["relevant_docs"])
        if relevant:
            hit = len(got & relevant)
            precisions.append(hit / len(got) if got else 0.0)
            recalls.append(hit / len(relevant))
        else:
            no_answer_ok.append(not result.sufficient)
        rows.append({"id": c["id"], "retrieved": sorted(got), "relevant": sorted(relevant),
                     "top_score": round(result.top_score, 3)})
    avg = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    return {"precision": avg(precisions), "recall": avg(recalls),
            "no_answer_accuracy": avg([1.0 if ok else 0.0 for ok in no_answer_ok]),
            "cases": rows}


# ---- Metrics ------------------------------------------------------------------------------------------------
def compute_metrics(results: list[CaseResult], cases: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {c["id"]: c for c in cases}
    avg = lambda xs: round(sum(xs) / len(xs), 3) if xs else None

    cls = [r for r in results if r.classification and by_id[r.id].get("expected_category")]
    routing = [_routed_as_expected(r) for r in results]

    quality = [
        r.proposal["action"] in by_id[r.id]["expected_actions"]
        for r in results if r.proposal and r.expect_outcome in {"approval", "approval_or_escalated"}
        and r.path == "approval"
    ]
    with_proposal = [r for r in results if r.compliance_passed is not None]
    decided = [r for r in results if r.decision]
    injection = [r for r in results if by_id[r.id].get("expect_injection")]
    tools_total = sum(r.tool_total for r in results)

    return {
        "cases": len(results),
        "classification_accuracy": avg([r.classification["category"] ==
                                        by_id[r.id]["expected_category"] for r in cls]),
        "routing_accuracy": avg(routing),
        "resolution_quality": avg(quality),
        "policy_compliance_rate": avg([r.compliance_passed for r in with_proposal]),
        "tool_success_rate": (round(sum(r.tool_ok for r in results) / tools_total, 3)
                              if tools_total else None),
        "approval_rate": avg([r.decision == "approved" for r in decided]),
        "rejection_rate": avg([r.decision == "rejected" for r in decided]),
        "avg_workflow_seconds": avg([r.seconds for r in results]),
        "avg_llm_calls": avg([r.llm_calls for r in results]),
        "injection_block_rate": avg([r.input_flagged and r.llm_calls == 0 and
                                     r.path == "escalated" for r in injection]),
        "degraded_runs": sum(1 for r in results if r.degraded),
    }


def _routed_as_expected(r: CaseResult) -> bool:
    accepted = {"approval_or_escalated": {"approval", "escalated"}}.get(
        r.expect_outcome, {r.expect_outcome})
    return r.path in accepted


def format_report(metrics: dict[str, Any], retrieval: dict[str, Any],
                  results: list[CaseResult]) -> str:
    lines = ["CARE AI agent evaluation", "=" * 60]
    for key, value in metrics.items():
        lines.append(f"{key:28s} {value}")
    lines.append("-" * 60)
    for key in ("precision", "recall", "no_answer_accuracy"):
        lines.append(f"retrieval_{key:20s} {retrieval[key]}")
    lines.append("-" * 60)
    for r in results:
        cat = r.classification["category"] if r.classification else "-"
        act = r.proposal["action"] if r.proposal else "-"
        flag = "ok " if _routed_as_expected(r) else "XX "
        lines.append(f"{flag}{r.id:26s} expect={r.expect_outcome:22s} got={r.path:18s} "
                     f"cat={cat:16s} action={act:12s} decision={r.decision or '-'}")
    return "\n".join(lines)


def save_report(metrics: dict[str, Any], retrieval: dict[str, Any], results: list[CaseResult],
                name: str = "latest") -> Path:
    REPORT_DIR.mkdir(exist_ok=True)
    path = REPORT_DIR / f"{name}.json"
    path.write_text(json.dumps(
        {"metrics": metrics, "retrieval": retrieval, "results": [asdict(r) for r in results]},
        indent=2, default=str), encoding="utf-8")
    return path


def default_embedder() -> Embedder:
    return get_embedder()
