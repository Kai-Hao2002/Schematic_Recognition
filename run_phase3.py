import os
from config import Config
from src.phase3_rag.analyzer import SoftwareImpactAnalyzer

def main():
    diff_report_path = os.path.join(Config.OUTPUT_DIR, "hw_diff_report.json")
    impact_output_path = os.path.join(Config.OUTPUT_DIR, "software_tasks.json")
    
    if not os.path.exists(diff_report_path):
        print("❌ 找不到 hw_diff_report.json，請確認 Phase 2 已正確執行。")
        return

    analyzer = SoftwareImpactAnalyzer()
    tasks = analyzer.analyze_impact(diff_report_path, impact_output_path)
    
    if tasks:
        print("\n=== 🎯 AI 生成的軟體修改任務預覽 ===")
        print(f"摘要: {tasks.get('summary', '')}")
        for idx, task in enumerate(tasks.get('jira_tasks', [])):
            print(f"\n[Ticket {idx+1}] {task['task_type']}: {task['title']}")
            print(f"說明: {task['description']}")

if __name__ == "__main__":
    main()