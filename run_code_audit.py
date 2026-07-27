#!/usr/bin/env python3
"""Phase 6 Source Code Audit (System Plan vs Phase 5 effective source resolution).

Reads the Phase 4 system_plan and the Phase 5 inventory + resolution graph, confirms the
comparison scope, and emits source_code_audit_report.json + software_tasks.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from phase3_knowledge.utils import load_json
from phase6_code_audit import Auditor


def _load(path: Path) -> dict:
    return load_json(path) if path.exists() else {}


def main() -> int:
    out = ROOT / "data" / "output"
    knowledge = ROOT / "data" / "knowledge"
    parser = argparse.ArgumentParser(description="Phase 6: source code audit.")
    parser.add_argument("--system-plan", type=Path, default=out / "system_plan.json")
    parser.add_argument("--source-inventory", type=Path, default=out / "source_code_inventory.json")
    parser.add_argument("--source-resolution", type=Path, default=out / "source_resolution_graph.json")
    parser.add_argument("--execution-context", type=Path, default=knowledge / "mappings" / "execution_context.json")
    parser.add_argument("--audit-output", type=Path, default=out / "source_code_audit_report.json")
    parser.add_argument("--tasks-output", type=Path, default=out / "software_tasks.json")
    args = parser.parse_args()

    auditor = Auditor(
        system_plan=_load(args.system_plan),
        inventory=_load(args.source_inventory),
        resolution=_load(args.source_resolution),
        context=_load(args.execution_context),
        output_dir=args.audit_output.parent,
        project_root=ROOT,
        input_paths=[args.system_plan, args.source_inventory, args.source_resolution, args.execution_context],
    )
    result = auditor.run()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
