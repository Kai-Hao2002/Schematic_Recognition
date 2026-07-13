import base64
import json
import httpx
from json_repair import repair_json
from openai import OpenAI
from config import Config

class LLMVisionParser:
    def __init__(self):
        # 依照 WNC 內部 API 格式進行初始化，並關閉 SSL 驗證 (verify=False)
        self.client = OpenAI(
            base_url=Config.ORION_BASE_URL,
            api_key=Config.ORION_API_KEY,   
            http_client=httpx.Client(verify=False)
        )
        
    def _encode_image(self, image_path: str) -> str:
        with open(image_path, "rb") as image_file:
            return base64.b64encode(image_file.read()).decode('utf-8')

    def parse_to_netlist(self, image_path: str, elements_map: list[dict]) -> dict:
        """將標註圖與 ID 對照表送給 Vision 模型萃取 Netlist"""
        
        base64_image = self._encode_image(image_path)
        
        # 準備 Prompt (加入 Set-of-Mark 的對照表)
        map_text = "\n".join([f"ID {e['som_id']}: {e['text']}" for e in elements_map])
        
        prompt = f"""
        You are an expert hardware schematic engineer.
        I have provided an image of a schematic with 'Set-of-Mark' red bounding boxes and IDs.
        Here is the text mapping for each ID:
        {map_text}
        
        Please trace the connections (wires) visually and output the topology in strict JSON format:
        {{
            "components": [...],
            "nets": [...],
            "power_rails": [...]
        }}
        Output ONLY JSON format, without any Markdown tags (like ```json).
        """

        print("  [LLM] 正在呼叫 Orion API 解析圖片...")
        
        # 呼叫 Orion Vision API
        completion = self.client.chat.completions.create(
            model=Config.VISION_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        # 前面處理圖片是存成 png，所以 MIME type 使用 image/png
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{base64_image}"}},
                    ],
                }
            ],
        )
        
        # 取得回傳內容
        message_content = completion.choices[0].message.content
        
        # 防呆：如果 API 回傳空值
        if message_content is None:
            print(f"⚠️ 警告：模型在解析此頁時回傳了空值 (None)！可能是觸發了 API 過濾或超載。")
            # 可以印出完整的 completion 來除錯看看 API 到底發生什麼事
            print(f"API 回應細節: {completion}")
            
            # 回傳空的預設結構，讓程式不要崩潰，繼續處理下一頁
            return {"components": [], "nets": [], "power_rails": []}
            
        response_text = message_content.strip()
        
        try:
            return json.loads(repair_json(response_text))
        except json.JSONDecodeError as e:
            print(f"❌ JSON 解析失敗！模型回傳的原始內容如下：\n{response_text}")
            raise e
