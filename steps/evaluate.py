"""
evaluate.py
─────────────────
Step 4：儲存 Netlist JSON + 輸出評估報告

輸入：Netlist dict、OCR 文字清單、輸出路徑
輸出：output/netlist_output.json + Terminal 評估報告
"""
import sys
import json
import re
from pathlib import Path


def save_and_evaluate(netlist: dict, ocr_texts: list[dict], output_path: str):
    """
    儲存 Netlist JSON 並計算 OCR 文字覆蓋率，輸出評估報告。

    Args:
        netlist:     Step 3 輸出的 Netlist dict
        ocr_texts:   Step 2 輸出的 OCR 文字清單
        output_path: 輸出 JSON 路徑
    """
    print(f"\n[Step 4] 儲存結果與評估")

    # 組合最終輸出結構
    output = {
        "metadata": {
            "tool":      "schematic_ai_mvp",
            "ocr_count": len(ocr_texts),
            "ocr_texts": [t["text"] for t in ocr_texts],
        },
        "netlist": netlist,
    }

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print(f"  ✓ Netlist 已存至：{out_path}")

    # ── 評估計算 ──────────────────────────────────────────────────────────
    if "parse_error" in netlist:
        print("\n  ✗ LLM 輸出解析失敗，無法評估，請檢查 output/llm_raw.json")
        return

    netlist_str = json.dumps(netlist, ensure_ascii=False)

    # 過濾掉太短的字（如單一字母），避免誤判
    ocr_words = [t["text"] for t in ocr_texts if len(t["text"]) > 2]
    matched = []
    missed = []
    for w in ocr_words:
        # 將諸如 C500|22UF/4V 這種拆成 ['C500', '22UF/4V']
        sub_words = re.split(r'[\s\|\~\-]', w)
        # 過濾掉太短的片段
        sub_words = [sw for sw in sub_words if len(sw) > 2]
        
        # 只要其中有一個有意義的片段出現在 JSON 裡，我們就當作這筆 OCR 被 LLM 成功採用了
        if any(sw in netlist_str for sw in sub_words):
            matched.append(w)
        else:
            missed.append(w)
    coverage  = len(matched) / len(ocr_words) * 100 if ocr_words else 0

    comp_count  = len(netlist.get("components",  []))
    net_count   = len(netlist.get("nets",        [])) 
    rail_count  = len(netlist.get("power_rails", []))

    # ── 報告輸出 ──────────────────────────────────────────────────────────
    sep = "=" * 52
    print(f"\n  {sep}")
    print(f"    評估報告")
    print(f"  {sep}")
    print(f"    OCR 辨識文字總數  ：{len(ocr_texts):>4}")
    print(f"    有效比對字數      ：{len(ocr_words):>4}  （長度 > 2）")
    print(f"    LLM 採用文字數    ：{len(matched):>4} / {len(ocr_words)}")
    print(f"    ─────────────────────────────────")
    print(f"    文字覆蓋率        ：{coverage:>6.1f}%")
    print(f"    ─────────────────────────────────")
    print(f"    辨識元件數        ：{comp_count:>4}")
    print(f"    辨識 Net 數       ：{net_count:>4}")
    print(f"    辨識電源軌數      ：{rail_count:>4}")
    print(f"  {sep}")

    # 判定結果
    if coverage >= 80:
        print(f"    ✅ 覆蓋率 {coverage:.1f}% ≥ 80%")
        print(f"       流程可行，建議繼續跑其他頁面驗證")
    elif coverage >= 60:
        print(f"    ⚠️  覆蓋率 {coverage:.1f}%（60~80%）")
        print(f"       建議：調整 Prompt 或將 DPI 提高至 300")
    else:
        print(f"    ❌ 覆蓋率 {coverage:.1f}% < 60%")
        print(f"       建議：加入 Real-ESRGAN 超解析前處理後重跑")

    print(f"  {sep}")

    # 列出未被採用的文字（方便找出遺漏的 Net Name）
    if missed:
        print(f"\n  未被 LLM 採用的文字（前 20 筆）：")
        for w in missed[:20]:
            print(f"    - {w}")
        if len(missed) > 20:
            print(f"    ... 共 {len(missed)} 筆")


# ── 單獨執行測試 ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from config import cfg
    cfg.validate()

    ocr_path = Path("output/ocr_result.json")
    llm_path = Path("output/llm_raw.json")

    if not ocr_path.exists() or not llm_path.exists():
        print("請先執行 ocr.py 和 llm_vision.py")
        sys.exit(1)

    with open(ocr_path) as f:
        ocr_texts = json.load(f)
    with open(llm_path) as f:
        llm_data = json.load(f)

    save_and_evaluate(llm_data["parsed"], ocr_texts, cfg.output_path)
