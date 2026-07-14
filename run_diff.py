import argparse
import os
from config import Config
from src.phase3_rag.analyzer import SoftwareImpactAnalyzer


def main():
    parser = argparse.ArgumentParser(description="Phase 3 - i.MX93 BSP software impact analysis from hw_diff_report.json")
    parser.add_argument(
        "--diff",
        default=os.path.join(Config.OUTPUT_DIR, "hw_diff_report.json"),
        help="Path to Phase 2 hw_diff_report.json",
    )
    parser.add_argument(
        "--output",
        default=os.path.join(Config.OUTPUT_DIR, "software_tasks.json"),
        help="Output path for software_tasks.json",
    )
    parser.add_argument(
        "--kb",
        action="append",
        default=None,
        help="Optional knowledge base txt path. Can be specified multiple times. Default: Config.KNOWLEDGE_DIR/*.txt",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Do not call LLM; generate rule-based fallback tasks only.",
    )
    args = parser.parse_args()

    if not os.path.exists(args.diff):
        print(f"❌ 找不到 hw diff report：{args.diff}")
        print("   請先執行 Phase 2 產生 hw_diff_report.json。")
        return

    analyzer = SoftwareImpactAnalyzer(
        knowledge_paths=args.kb,
        use_llm=not args.no_llm,
    )
    report = analyzer.analyze_impact(args.diff, args.output)

    if report:
        print("\n=== 🎯 Phase 3 軟體修改任務預覽 ===")
        print(f"摘要: {report.get('summary', '')}")
        print(f"限制: {report.get('confidence_note', '')}")
        tasks = report.get("software_tasks") or report.get("jira_tasks") or []
        for idx, task in enumerate(tasks, 1):
            print(f"\n[Task {idx}] {task.get('priority', 'P2')} | {task.get('task_type', '')}: {task.get('title', '')}")
            print(f"Domain: {task.get('domain', '')} | Confidence: {task.get('confidence', '')} | Review: {task.get('review_required', True)}")
            rationale = task.get("rationale") or task.get("description") or ""
            print(f"說明: {rationale[:300]}{'...' if len(rationale) > 300 else ''}")
            evidence = task.get("evidence") or []
            if evidence:
                print("Evidence: " + ", ".join(map(str, evidence[:10])))


if __name__ == "__main__":
    main()
