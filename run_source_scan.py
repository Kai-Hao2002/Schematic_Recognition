#!/usr/bin/env python3
"""Phase 5 Source Code Inventory & Source Resolution (scaffold).

Scans the WNC board's target BSP (Linux + optional U-Boot) as the sole audit target,
and OPTIONALLY a baseline BSP as reference-only material (known-good porting template +
shared-ness / removal ground truth). Baseline source is never the audit target — see
README Phase 5.

NOTE: the scanning logic is not implemented yet; this scaffold wires the CLI and emits
well-formed stub artifacts so the interface (incl. --baseline-linux-root) is stable for
Phase 6.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from phase3_knowledge.utils import load_json
from phase5_source_scan import SourceScanner


def main() -> int:
    out = ROOT / "data" / "output"
    knowledge = ROOT / "data" / "knowledge"
    parser = argparse.ArgumentParser(
        description="Phase 5: source code inventory + effective-config resolution (scaffold)."
    )
    # WNC custom board = the audit target.
    parser.add_argument("--linux-root", type=Path, required=True,
                        help="WNC board Linux/BSP source root (audit target).")
    parser.add_argument("--uboot-root", type=Path, default=None,
                        help="WNC board U-Boot source root (audit target, optional).")
    # Baseline board = reference only, never the audit target.
    parser.add_argument("--baseline-linux-root", type=Path, default=None,
                        help="OPTIONAL baseline Linux/BSP source root — reference only "
                             "(known-good porting template + removal ground truth), never audited.")
    parser.add_argument("--baseline-uboot-root", type=Path, default=None,
                        help="OPTIONAL baseline U-Boot source root — reference only.")
    parser.add_argument("--board-name", default="wnc_board",
                        help="Board target name (WNC custom board).")
    parser.add_argument("--execution-context", type=Path,
                        default=knowledge / "mappings" / "execution_context.json")
    parser.add_argument("--output", type=Path, default=out / "source_code_inventory.json",
                        help="Inventory output path; source_resolution_graph.json is written alongside it.")
    args = parser.parse_args()

    context = load_json(args.execution_context) if args.execution_context.exists() else {}

    scanner = SourceScanner(
        linux_root=args.linux_root,
        uboot_root=args.uboot_root,
        baseline_linux_root=args.baseline_linux_root,
        baseline_uboot_root=args.baseline_uboot_root,
        board_name=args.board_name,
        context=context,
        output_dir=args.output.parent,
        project_root=ROOT,
    )
    result = scanner.run()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
