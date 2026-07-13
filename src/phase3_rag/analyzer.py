import json
import httpx
from openai import OpenAI
from config import Config

class SoftwareImpactAnalyzer:
    def __init__(self):
        self.client = OpenAI(
            base_url=Config.ORION_BASE_URL,
            api_key=Config.ORION_API_KEY,   
            http_client=httpx.Client(verify=False)
        )

    def _load_knowledge_base(self) -> str:
        kb_path = Config.KNOWLEDGE_DIR / "imx93_bsp_guide.txt"
        if kb_path.exists():
            with open(kb_path, 'r', encoding='utf-8') as f:
                return f.read()
        return "No specific knowledge base provided."

    def _summarize_diff(self, diff_data: dict) -> str:
        """過濾掉繁瑣的陣列，只保留關鍵的新增/刪除/修改項目，減少 Token 使用量"""
        summary_lines = []
        
        # 提取新增的項目
        added = diff_data.get("dictionary_item_added", [])
        if added:
            summary_lines.append("=== 新增的項目 (Added) ===")
            for item in added:
                summary_lines.append(f"- {item}")
                
        # 提取移除的項目
        removed = diff_data.get("dictionary_item_removed", [])
        if removed:
            summary_lines.append("=== 移除的項目 (Removed) ===")
            for item in removed:
                summary_lines.append(f"- {item}")

        # 提取改變的項目 (如電阻值改變)
        changed = diff_data.get("values_changed", {})
        if changed:
            summary_lines.append("=== 變更的數值 (Changed) ===")
            for key, val in changed.items():
                # 這裡只取簡短的 summary，避免印出巨大的 new_value dict
                summary_lines.append(f"- {key} changed.")
                
        # 如果經過精簡後什麼都沒有，就回傳原始 JSON 的部分字串
        if not summary_lines:
            return json.dumps(diff_data, indent=2)[:3000] + "\n... (truncated)"
            
        return "\n".join(summary_lines)

    def analyze_impact(self, diff_json_path: str, output_path: str) -> dict:
        print("🧠 開始進行 Phase 3: 軟硬體影響評估與任務生成...")
        
        with open(diff_json_path, 'r', encoding='utf-8') as f:
            diff_data = json.load(f)
            
        kb_text = self._load_knowledge_base()
        
        # 產生精簡版的 Diff，避免塞爆 LLM
        simplified_diff = self._summarize_diff(diff_data)
        
        system_prompt = """
        You are a Senior Linux BSP and System Architect specializing in NXP i.MX series.
        Analyze the hardware schematic diff and determine the required software modifications.
        Output ONLY valid JSON format.
        
        {
          "summary": "A brief overview.",
          "jira_tasks": [
            {
              "task_type": "Device Tree Update",
              "title": "Title here",
              "description": "Details here",
              "estimated_effort_hours": 4
            }
          ]
        }
        """

        user_prompt = f"""
        Knowledge Base:
        {kb_text}
        
        Hardware Diff Summary:
        {simplified_diff}
        """

        print("  [LLM] 正在呼叫 Orion API 進行架構推理...")
        
        try:
            completion = self.client.chat.completions.create(
                model=Config.TEXT_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                max_tokens=4096
            )
            
            message_content = completion.choices[0].message.content
            
            # 防呆：確認是否回傳空值
            if message_content is None:
                print("⚠️ 警告：模型回傳了空值 (None)！可能是因為硬體差異過大觸發了 Content Filter 或是回覆為空。")
                return {}
                
            response_text = message_content.strip()
            
            if response_text.startswith("```json"):
                response_text = response_text[7:]
            if response_text.startswith("```"):
                response_text = response_text[3:]
            if response_text.endswith("```"):
                response_text = response_text[:-3]
                
            response_text = response_text.strip()
            
            impact_report = json.loads(response_text)
            
            with open(output_path, 'w', encoding='utf-8') as f:
                json.dump(impact_report, f, indent=4, ensure_ascii=False)
                
            print(f"✅ 評估完成！軟體任務報告已儲存至：{output_path}")
            return impact_report
            
        except Exception as e:
            print(f"❌ 發生未預期的錯誤: {e}")
            return {}