"""
llm_vision.py
───────────────────
Step 3：LLM Vision → Netlist JSON

輸入：PNG 圖片路徑 + OCR 文字清單
輸出：Netlist dict（元件、Net、電源軌）
支援：OpenAI GPT-4o / Anthropic Claude（由 .env LLM_PROVIDER 切換）
"""

import base64
import json
import sys
from pathlib import Path
from config import cfg
from openai import OpenAI
import httpx


# ── 共用：圖片轉 Base64 ───────────────────────────────────────────────────

def image_to_base64(img_path: str) -> str:
    with open(img_path, "rb") as f:
        return base64.standard_b64encode(f.read()).decode("utf-8")


# ── Prompt 模板 ───────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are an expert hardware engineer specializing in reading
electronic schematics, with deep knowledge of i.MX SoC platforms, PMIC circuits,
DDR memory interfaces, USB, SD/ETH, and RF layouts.

Your task is to analyze a schematic image and output a structured Netlist JSON.
Be conservative: if you are not certain about a connection, mark it with
"confidence": "low" rather than guessing."""


def build_user_prompt(ocr_texts: list[dict]) -> str:
    ocr_summary = "\n".join(
        f'  [ID: {t["id"]}] "{t["text"]}"'
        for t in ocr_texts
    )
    return f"""Analyze this schematic image. The image has been annotated with red bounding boxes and ID tags.

The OCR tool extracted the following text labels corresponding to those IDs:

{ocr_summary}

Map EVERY ID to its component or net name. To save tokens, output a COMPACT JSON format:
{{
  "page_description": "brief description",
  "components": [
    {{
      "ref": "U1",
      "type": "PMIC",
      "nets": ["VSYS_5V0", "GND", "VDD_3V3"] 
    }}
  ],
  "power_rails": [
    {{
      "name": "VDD_3V3",
      "voltage": "3.3V"
    }}
  ]
}}

Notice that for components, we ONLY list the unique net names it connects to in the "nets" array. Do not list individual pins.
Output ONLY valid JSON. No markdown fences."""

# ── OpenAI────────────────────────────────────────────────────────

def _call_openai(img_path: str, ocr_texts: list[dict], cfg) -> str:
    # 使用 httpx 關閉 SSL 驗證以適應公司內網
    http_client = httpx.Client(verify=False)
    
    client = OpenAI(
        base_url=cfg.openai_base_url,
        api_key=cfg.openai_api_key,
        http_client=http_client
    )
    b64_img = image_to_base64(img_path)

    response = client.chat.completions.create(
        model=cfg.llm_model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{b64_img}",
                            "detail": "high",
                        },
                    },
                    {"type": "text", "text": build_user_prompt(ocr_texts)},
                ],
            },
        ],
        max_tokens=cfg.llm_max_tokens
    )
    #print("【DEBUG 完整回應】", response) 
    return response.choices[0].message.content.strip()


# ── JSON 清洗：處理 LLM 可能多包的 markdown fences ────────────────────────

def _clean_json(raw: str) -> str:
    if raw.startswith("```"):
        parts = raw.split("```")
        # parts[1] 是 fences 內的內容
        raw = parts[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip()


# ── 主函式 ────────────────────────────────────────────────────────────────

def llm_vision_analysis(img_path: str, ocr_texts: list[dict], cfg) -> dict:
    """
    將圖片 + OCR 文字清單送給 LLM，推理連接關係，回傳 Netlist dict。

    Args:
        img_path:  圖片路徑（Step 1 輸出）
        ocr_texts: OCR 文字清單（Step 2 輸出）
        cfg:       Config 物件（含 API Key、model 等設定）

    Returns:
        Netlist dict
    """
    print(f"\n[Step 3] LLM Vision 分析連接關係")
    # === 新增：改用我們畫了紅框的標註圖片 ===
    annotated_img_path = Path("output") / f"{Path(img_path).stem}_annotated.png"
    if annotated_img_path.exists():
        img_path = str(annotated_img_path)
        print(f"  ✓ 使用帶有 ID 標註的圖片進行推理：{img_path}")
    # ======================================
    print(f"  Provider : {cfg.llm_provider}")
    print(f"  Model    : {cfg.llm_model}")
    print(f"  OCR 輸入 : {len(ocr_texts)} 個文字區塊")

    # 根據 provider 選擇呼叫方式
    if cfg.llm_provider == "openai":
        raw = _call_openai(img_path, ocr_texts, cfg)
    else:
        print(f"  ✗ 不支援的 LLM_PROVIDER：{cfg.llm_provider}（請設定為 openai）")
        sys.exit(1)

    # 清洗並解析 JSON
    cleaned = _clean_json(raw)
    try:
        netlist = json.loads(cleaned)
        print(f"  ✓ LLM 解析成功")
        print(f"    頁面描述：{netlist.get('page_description', '(無)')}")
        print(f"    元件數  ：{len(netlist.get('components', []))}")
        print(f"    Net 數  ：{len(netlist.get('nets', []))}")
        print(f"    電源軌  ：{len(netlist.get('power_rails', []))}")
        if netlist.get("confidence_notes"):
            print(f"    ⚠  不確定區域：{netlist['confidence_notes']}")
    except json.JSONDecodeError as e:
        print(f"  ✗ JSON 解析失敗：{e}")
        print(f"  原始回應（前 500 字）：\n{raw[:500]}")
        # 保留原始回應方便 debug
        netlist = {"raw_response": raw, "parse_error": str(e)}

    # 存中間結果
    out_path = Path("output") / "llm_raw.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"raw": raw, "parsed": netlist}, f, indent=2, ensure_ascii=False)
    print(f"  ✓ LLM 原始回應已存至：{out_path}")

    return netlist


# ── 單獨執行測試 ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent.parent))
    cfg.validate()

    ocr_cache = Path("output/ocr_result.json")
    if not ocr_cache.exists():
        print("找不到 output/ocr_result.json，請先執行 ocr.py")
        sys.exit(1)

    with open(ocr_cache) as f:
        ocr_texts = json.load(f)

    netlist = llm_vision_analysis("output/page_00.png", ocr_texts, cfg)
    print(f"\n完成！元件數：{len(netlist.get('components', []))}")
