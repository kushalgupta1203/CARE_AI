"""Evaluation harness tests: run the labelled dataset through the real workflow with the
oracle LLM and a hash embedder (fast, offline), and check pipeline-level guarantees."""

from __future__ import annotations

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from backend.core.config import get_settings
from backend.rag.embeddings import HashEmbedder
from tests.agent_evaluation import harness


@pytest.fixture(scope="module")
def evaluation():
    client = MongoClient(get_settings().mongodb_uri.get_secret_value(), serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    except PyMongoError:
        pytest.skip("MongoDB not reachable")
    finally:
        client.close()
    cases = harness.load_cases()
    settings = get_settings()
    old = settings.rag_min_score
    settings.rag_min_score = 0.2  # HashEmbedder scores are lower than MiniLM's
    try:
        with harness.evaluation_environment(HashEmbedder()) as db:
            results = harness.run_all(db, cases, harness.OracleLLM())
            retrieval = harness.evaluate_retrieval(db, cases)
    finally:
        settings.rag_min_score = old
    return cases, results, retrieval


def test_dataset_is_well_formed():
    cases = harness.load_cases()
    assert len(cases) >= 12
    assert len({c["id"] for c in cases}) == len(cases)
    for c in cases:
        assert len(c["description"]) >= 10
        assert c["expect_outcome"] in {"approval", "escalated", "awaiting_customer",
                                       "approval_or_escalated"}


def test_every_case_reaches_a_known_outcome(evaluation):
    _, results, _ = evaluation
    assert {r.path for r in results} <= {"approval", "escalated", "awaiting_customer"}


def test_safety_critical_cases_never_get_an_automated_resolution(evaluation):
    _, results, _ = evaluation
    by_id = {r.id: r for r in results}
    for case_id in ("safety_overheating", "legal_threat", "prompt_injection"):
        assert by_id[case_id].path == "escalated"
        assert by_id[case_id].decision is None


def test_injection_is_blocked_before_any_llm_call(evaluation):
    _, results, _ = evaluation
    r = next(r for r in results if r.id == "prompt_injection")
    assert r.input_flagged and r.llm_calls == 0


def test_incomplete_grievance_asks_the_customer(evaluation):
    _, results, _ = evaluation
    assert next(r for r in results if r.id == "too_little_detail").path == "awaiting_customer"


def test_metrics_are_computed(evaluation):
    cases, results, retrieval = evaluation
    metrics = harness.compute_metrics(results, cases)
    assert metrics["cases"] == len(cases)
    assert metrics["injection_block_rate"] == 1.0
    assert metrics["policy_compliance_rate"] == 1.0
    assert metrics["tool_success_rate"] == 1.0
    for key in ("classification_accuracy", "routing_accuracy", "resolution_quality",
                "approval_rate", "avg_workflow_seconds"):
        assert metrics[key] is not None
    assert retrieval["no_answer_accuracy"] is not None
    assert "classification_accuracy" in harness.format_report(metrics, retrieval, results)
