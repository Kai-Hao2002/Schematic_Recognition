#!/usr/bin/env python3
"""Phase 3 knowledge and evidence indexing. No Orion API call is made here."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from phase3_knowledge.knowledge_indexer import KnowledgeIndexer
from phase3_knowledge.utils import load_json


def main() -> int:
    parser = argparse.ArgumentParser(description="Build versioned, traceable Phase 3 knowledge artifacts.")
    parser.add_argument("--knowledge-dir", type=Path, default=ROOT / "data" / "knowledge")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "output")
    parser.add_argument("--execution-context", type=Path, default=None, help="Default: <knowledge-dir>/mappings/execution_context.json")
    args = parser.parse_args()
    context_path = args.execution_context or args.knowledge_dir / "mappings" / "execution_context.json"
    context = load_json(context_path) if context_path.exists() else {}
    result = KnowledgeIndexer(args.knowledge_dir, args.output_dir, ROOT, context).run()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
