"""Command line entry point for the agent evaluation.

  python -m tests.agent_evaluation.run_eval --llm oracle     # wiring check, no API calls
  python -m tests.agent_evaluation.run_eval --llm gemini     # real model (about 80-100 calls)
"""

from __future__ import annotations

import argparse
import sys

from backend.agents.llm_factory import get_llm_client
from tests.agent_evaluation import harness


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the CARE AI agent workflow")
    parser.add_argument("--llm", choices=["oracle", "gemini"], default="oracle")
    parser.add_argument("--embedder", choices=["real", "hash"], default="real",
                        help="'hash' avoids loading MiniLM (retrieval numbers are then not meaningful)")
    parser.add_argument("--case", action="append", help="run only these case ids")
    parser.add_argument("--name", default=None, help="report file name (default: <llm>)")
    args = parser.parse_args(argv)

    cases = harness.load_cases()
    if args.case:
        cases = [c for c in cases if c["id"] in set(args.case)]
    llm = harness.OracleLLM() if args.llm == "oracle" else get_llm_client()
    embedder = None
    if args.embedder == "hash":
        from backend.rag.embeddings import HashEmbedder
        embedder = HashEmbedder()

    with harness.evaluation_environment(embedder) as db:
        results = harness.run_all(db, cases, llm)
        retrieval = harness.evaluate_retrieval(db, cases)
    metrics = harness.compute_metrics(results, cases)
    print(harness.format_report(metrics, retrieval, results))
    path = harness.save_report(metrics, retrieval, results, args.name or args.llm)
    print(f"\nReport written to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
