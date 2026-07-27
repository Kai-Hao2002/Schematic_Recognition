#!/usr/bin/env python3
"""End-to-end pipeline orchestrator (Phases 2-7).

Runs the offline-capable chain by default:

    knowledge -> system_plan -> code_audit -> report

Optional stages (opt-in, because they need extra inputs):
    --with-ingest        re-run netlist ingest for baseline + wnc_board
    --with-diff          re-run the hardware diff + review
    --with-source-scan   run Phase 5 (requires --linux-root; --uboot-root optional)

Pass-through flags: --llm (system_plan + report narrative), --jira / --jira-project /
--push (report). Each stage is a subprocess; a failing stage is reported and the pipeline
continues (downstream artifacts degrade gracefully), and the process exits non-zero if any
stage failed.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "output"


def _run(label: str, cmd: list[str]) -> bool:
    print(f"\n=== {label} ===\n$ {' '.join(cmd)}", flush=True)
    proc = subprocess.run([sys.executable, *cmd], cwd=str(ROOT))
    ok = proc.returncode == 0
    if not ok:
        print(f"!! stage '{label}' failed (exit {proc.returncode}); continuing", file=sys.stderr, flush=True)
    return ok


def main() -> int:
    p = argparse.ArgumentParser(description="Run the i.MX93 HW-SW analyzer pipeline (Phases 2-7).")
    p.add_argument("--with-ingest", action="store_true", help="re-run netlist ingest (baseline + wnc_board)")
    p.add_argument("--with-diff", action="store_true", help="re-run hardware diff + review")
    p.add_argument("--with-source-scan", action="store_true", help="run Phase 5 source scan (needs --linux-root)")
    p.add_argument("--linux-root", type=Path, default=None)
    p.add_argument("--uboot-root", type=Path, default=None)
    p.add_argument("--baseline-linux-root", type=Path, default=None)
    p.add_argument("--board-name", default="wnc_board")
    p.add_argument("--llm", action="store_true", help="enable the LLM advisory layer (system_plan + report)")
    p.add_argument("--llm-limit", type=int, default=40)
    p.add_argument("--jira", action="store_true")
    p.add_argument("--jira-project", default=None)
    p.add_argument("--push", action="store_true")
    args = p.parse_args()

    results: list[tuple[str, bool]] = []

    if args.with_ingest:
        results.append(("ingest:baseline", _run("ingest:baseline", [
            "run_netlist_ingest.py", "--netlist-dir", "data/raw/baseline/netlist",
            "--board-id", "NXP_IMX93_EVK_SOM", "--output-name", "baseline"])))
        results.append(("ingest:wnc", _run("ingest:wnc", [
            "run_netlist_ingest.py", "--netlist-dir", "data/raw/wnc_board/netlist",
            "--board-id", "WNC_IMX93_CUSTOM", "--output-name", "wnc_board"])))

    if args.with_diff:
        results.append(("diff", _run("diff", [
            "run_diff.py",
            "--baseline", "data/output/baseline_hardware_graph.json",
            "--custom", "data/output/wnc_board_hardware_graph.json",
            "--baseline-validation", "data/output/baseline_validation_report.json",
            "--custom-validation", "data/output/wnc_board_validation_report.json",
            "--mapping", "data/knowledge/mappings/board_mapping.json",
            "--output", "data/output/hw_diff_report.json",
            "--review-output", "data/output/hw_diff_review.json"])))

    results.append(("knowledge", _run("knowledge", ["run_knowledge.py"])))

    sp_cmd = ["run_system_plan.py"]
    if args.llm:
        sp_cmd += ["--llm", "--llm-limit", str(args.llm_limit)]
    results.append(("system_plan", _run("system_plan", sp_cmd)))

    if args.with_source_scan:
        if args.linux_root:
            ss = ["run_source_scan.py", "--linux-root", str(args.linux_root), "--board-name", args.board_name]
            if args.uboot_root:
                ss += ["--uboot-root", str(args.uboot_root)]
            if args.baseline_linux_root:
                ss += ["--baseline-linux-root", str(args.baseline_linux_root)]
            results.append(("source_scan", _run("source_scan", ss)))
        else:
            print("!! --with-source-scan requires --linux-root; skipping Phase 5", file=sys.stderr)
            results.append(("source_scan", False))

    results.append(("code_audit", _run("code_audit", ["run_code_audit.py"])))

    report_cmd = ["run_report.py"]
    if args.llm:
        report_cmd.append("--llm")
    if args.jira or args.push:
        report_cmd.append("--jira")
    if args.jira_project:
        report_cmd += ["--jira-project", args.jira_project]
    if args.push:
        report_cmd.append("--push")
    results.append(("report", _run("report", report_cmd)))

    print("\n=== pipeline summary ===")
    for label, ok in results:
        print(f"  {'ok  ' if ok else 'FAIL'} {label}")
    failed = [label for label, ok in results if not ok]
    if failed:
        print(f"\n{len(failed)} stage(s) failed: {', '.join(failed)}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
