#!/usr/bin/env python3
"""Phase 4 System Plan generation.

Deterministic core derives evidence-constrained software-plan candidates from the
Phase 2 hardware diff/review and Phase 3 knowledge. The optional --llm flag adds
advisory rationale via the WNC Orion API; it never changes actionability and the
run stays fully functional offline without it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from phase3_knowledge.utils import load_json
from phase4_system_plan import SystemPlanner


def main() -> int:
    out = ROOT / "data" / "output"
    knowledge = ROOT / "data" / "knowledge"
    parser = argparse.ArgumentParser(description="Build the evidence-constrained Phase 4 System Plan.")
    parser.add_argument("--mode", default="baseline-diff")
    parser.add_argument("--diff", type=Path, default=out / "hw_diff_report.json")
    parser.add_argument("--diff-review", type=Path, default=out / "hw_diff_review.json")
    parser.add_argument("--knowledge", type=Path, default=out / "knowledge_index.json")
    parser.add_argument("--evidence", type=Path, default=out / "evidence_catalog.json")
    parser.add_argument("--execution-context", type=Path, default=knowledge / "mappings" / "execution_context.json")
    parser.add_argument("--output", type=Path, default=out / "system_plan.json")
    parser.add_argument("--llm", action="store_true", help="Enable optional Orion LLM advisory layer (requires ORION_API_KEY + network).")
    parser.add_argument("--llm-limit", type=int, default=40, help="Max plan items sent to the LLM (highest-priority first). ~3-4s each.")
    args = parser.parse_args()

    missing = [p for p in (args.diff, args.diff_review, args.knowledge, args.evidence) if not p.exists()]
    if missing:
        print(json.dumps({"status": "blocked", "reason": "missing_inputs", "missing": [str(p) for p in missing]}, ensure_ascii=False, indent=2))
        return 1

    context = load_json(args.execution_context) if args.execution_context.exists() else {}

    planner = SystemPlanner(
        diff=load_json(args.diff),
        diff_review=load_json(args.diff_review),
        knowledge_index=load_json(args.knowledge),
        evidence_catalog=load_json(args.evidence),
        context=context,
        output_dir=args.output.parent,
        project_root=ROOT,
        input_paths=[args.diff, args.diff_review, args.knowledge, args.evidence],
        mode=args.mode,
        enable_llm=args.llm,
        llm_limit=args.llm_limit,
    )
    result = planner.run()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.get("status") == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
