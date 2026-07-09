"""
main.py
───────
Schematic AI MVP — 主進入點

從 .env 讀取所有設定，依序執行四個步驟：
    Step 1: PDF → 圖片
    Step 2: PaddleOCR 文字辨識
    Step 3: LLM Vision 連接關係推理
    Step 4: 儲存 Netlist JSON + 評估報告

執行方式：
    python main.py

也可加 --skip-ocr 跳過 OCR（使用快取），加速重複測試：
    python main.py --skip-ocr
"""

import argparse
import sys
from pathlib import Path

from config import cfg
from steps  import (
    pdf_to_image,
    run_ocr,
    load_ocr_cache,
    llm_vision_analysis,
    save_and_evaluate,
)


def parse_args():
    parser = argparse.ArgumentParser(description="Schematic AI MVP Pipeline")
    parser.add_argument(
        "--skip-ocr",
        action="store_true",
        help="跳過 OCR，直接讀取 output/ocr_result.json（已跑過 Step 2 時使用）",
    )
    parser.add_argument(
        "--skip-llm",
        action="store_true",
        help="跳過 LLM，直接讀取 output/llm_raw.json（已跑過 Step 3 時使用）",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    # ── 啟動驗證 ─────────────────────────────────────────────────────────
    cfg.validate()

    print("\n" + "=" * 52)
    print("   Schematic AI MVP Pipeline")
    print("=" * 52)
    print(f"   PDF    : {cfg.pdf_path}")
    print(f"   Page   : {cfg.pdf_page + 1}（index={cfg.pdf_page}）")
    print(f"   DPI    : {cfg.pdf_dpi}")
    print(f"   LLM    : {cfg.llm_provider} / {cfg.llm_model}")
    print(f"   Output : {cfg.output_path}")
    print("=" * 52)

    # ── Step 1：PDF → 圖片 ───────────────────────────────────────────────
    img_path = pdf_to_image(cfg.pdf_path, cfg.pdf_page, cfg.pdf_dpi)

    # ── Step 2：OCR ──────────────────────────────────────────────────────
    if args.skip_ocr:
        cache = "output/ocr_result.json"
        if not Path(cache).exists():
            print(f"\n[Step 2] ✗ 找不到快取 {cache}，請先跑一次完整流程")
            sys.exit(1)
        print(f"\n[Step 2] 跳過 OCR，載入快取：{cache}")
        ocr_texts = load_ocr_cache(cache)
        print(f"  ✓ 載入 {len(ocr_texts)} 個文字區塊")
    else:
        ocr_texts = run_ocr(img_path)

    # ── Step 3：LLM Vision ───────────────────────────────────────────────
    if args.skip_llm:
        import json
        cache = "output/llm_raw.json"
        if not Path(cache).exists():
            print(f"\n[Step 3] ✗ 找不到快取 {cache}，請先跑一次完整流程")
            sys.exit(1)
        print(f"\n[Step 3] 跳過 LLM，載入快取：{cache}")
        with open(cache, encoding="utf-8") as f:
            netlist = json.load(f)["parsed"]
        print(f"  ✓ 載入快取 Netlist")
    else:
        netlist = llm_vision_analysis(img_path, ocr_texts, cfg)

    # ── Step 4：評估 + 儲存 ──────────────────────────────────────────────
    save_and_evaluate(netlist, ocr_texts, cfg.output_path)

    print(f"\n✅ 完成！最終輸出：{cfg.output_path}\n")


if __name__ == "__main__":
    main()
