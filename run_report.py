#!/usr/bin/env python3
"""Phase 7 Engineering Report.

Consolidates the pipeline artifacts (Phase 2 diff + review, Phase 3 knowledge validation,
Phase 4 system plan, Phase 5 inventory + resolution, Phase 6 audit + tasks) into
engineering_report.json (+ engineering_report.md from M2). Every input is optional: a
missing artifact degrades its report section rather than failing the run.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from phase3_knowledge.utils import load_json
from phase7_report import JiraClient, ReportWriter


def _load(path: Path) -> dict:
    return load_json(path) if path and path.exists() else {}


def main() -> int:
    out = ROOT / "data" / "output"
    knowledge = ROOT / "data" / "knowledge"
    parser = argparse.ArgumentParser(description="Phase 7: engineering report.")
    parser.add_argument("--diff", type=Path, default=out / "hw_diff_report.json")
    parser.add_argument("--diff-review", type=Path, default=out / "hw_diff_review.json")
    parser.add_argument("--knowledge-validation", type=Path, default=out / "knowledge_validation_report.json")
    parser.add_argument("--system-plan", type=Path, default=out / "system_plan.json")
    parser.add_argument("--source-inventory", type=Path, default=out / "source_code_inventory.json")
    parser.add_argument("--source-resolution", type=Path, default=out / "source_resolution_graph.json")
    parser.add_argument("--audit", type=Path, default=out / "source_code_audit_report.json")
    parser.add_argument("--tasks", type=Path, default=out / "software_tasks.json")
    parser.add_argument("--execution-context", type=Path, default=knowledge / "mappings" / "execution_context.json")
    parser.add_argument("--report-json", type=Path, default=out / "engineering_report.json")
    parser.add_argument("--jira", action="store_true", help="build a Jira export (dry-run) from the software tasks")
    parser.add_argument("--jira-project", default=None, help="Jira project key (required for --push)")
    parser.add_argument("--push", action="store_true", help="actually create Jira issues (needs creds + --jira-project)")
    parser.add_argument("--llm", action="store_true", help="use the LLM to rewrite ONLY the executive-summary prose (advisory)")
    args = parser.parse_args()

    narrator = None
    if args.llm:
        from phase7_report.llm_narrative import NarrativeAssistant
        narrator = NarrativeAssistant()
        for w in narrator.warnings:
            print(f"[llm] {w}", file=sys.stderr)

    input_paths = [
        args.diff, args.diff_review, args.knowledge_validation, args.system_plan,
        args.source_inventory, args.source_resolution, args.audit, args.tasks,
        args.execution_context,
    ]
    writer = ReportWriter(
        diff=_load(args.diff),
        diff_review=_load(args.diff_review),
        knowledge_validation=_load(args.knowledge_validation),
        system_plan=_load(args.system_plan),
        inventory=_load(args.source_inventory),
        resolution=_load(args.source_resolution),
        audit=_load(args.audit),
        tasks=_load(args.tasks),
        context=_load(args.execution_context),
        output_dir=args.report_json.parent,
        project_root=ROOT,
        input_paths=input_paths,
        narrator=narrator,
    )
    result = writer.run()

    if args.jira or args.push:
        report = writer.build()
        tasks = report["data"]["tasks"]["items"]
        # full task records (with steps/rollback) come from software_tasks.json, not the
        # compact report copy — the Jira description needs them.
        full_tasks = _load(args.tasks).get("data", {}).get("tasks", [])
        jira = JiraClient(project_key=args.jira_project)
        result["jira"] = jira.run(
            full_tasks or tasks,
            report_meta={"execution_context_id": report.get("execution_context_id", "missing")},
            output_dir=args.report_json.parent,
            push=args.push,
        )

    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
