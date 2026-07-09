"""
ocr.py
────────────
Step 2：PaddleOCR → 文字區塊清單

輸入：PNG 圖片路徑
輸出：OCR 結果 list[dict]，同時存成 output/ocr_result.json
"""

import json
from pathlib import Path


def run_ocr(img_path: str) -> list[dict]:
    """
    對圖片執行 PaddleOCR，回傳所有文字區塊。

    Args:
        img_path: 圖片路徑（Step 1 輸出）

    Returns:
        list of dict，每筆格式：
        {
            "text":       "I2C_SDA",
            "confidence": 0.97,
            "box":        [[x1,y1],[x2,y1],[x2,y2],[x1,y2]],
            "center_x":   312,
            "center_y":   145
        }
    """
    print(f"\n[Step 2] PaddleOCR 文字辨識")
    print(f"  圖片：{img_path}")

    try:
        from paddleocr import PaddleOCR
        import paddleocr as _pocr
        _version = getattr(_pocr, "__version__", "unknown")
    except ImportError:
        print("  ✗ 找不到 paddleocr，請執行：pip install paddleocr paddlepaddle")
        raise

    print(f"  PaddleOCR 版本：{_version}")

    # PaddleOCR v3.x 大幅改版，舊參數（use_angle_cls, show_log, lang）已移除
    # v3.x 用 ocr_version / text_recognition_model_name 控制語言
    # 最簡單的初始化方式：不帶任何參數，使用預設英文模型
    try:
        # v3.x 寫法
        ocr = PaddleOCR(ocr_version="PP-OCRv4")
    except TypeError:
        # fallback：v2.x 舊版寫法
        ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)

    # v3.x：ocr() 直接回傳 list of Result 物件
    # v2.x：回傳 list of list
    raw_result = ocr.ocr(img_path)

    texts = []

    # ── 相容 v2.x 與 v3.x 兩種回傳格式 ──────────────────────────────────
    # v2.x 格式：list[ list[ [box, (text, conf)], ... ] ]
    # v3.x 格式：list[ Result ]，Result 有 .boxes / .rec_scores / .rec_texts 屬性

    def _parse_v2(result):
        rows = []
        for page in result:
            if not page:
                continue
            for line in page:
                box, (text, confidence) = line
                rows.append((box, text, float(confidence)))
        return rows

    def _parse_v3(result):
        rows = []
        for res in result:
            # res 可能是 Result 物件或 dict
            if hasattr(res, "rec_texts"):
                for box, text, conf in zip(res.boxes, res.rec_texts, res.rec_scores):
                    rows.append((box, text, float(conf)))
            elif isinstance(res, dict):
                for box, text, conf in zip(
                    res.get("boxes", []),
                    res.get("rec_texts", []),
                    res.get("rec_scores", []),
                ):
                    rows.append((box, text, float(conf)))
        return rows

    # 自動判斷格式
    parsed_lines = []
    if raw_result:
        first = raw_result[0]
        if isinstance(first, list):
            # v2.x：第一層是 list（每頁結果）
            parsed_lines = _parse_v2(raw_result)
        else:
            # v3.x：第一層是 Result 物件或 dict
            parsed_lines = _parse_v3(raw_result)

    for box, text, confidence in parsed_lines:
        texts.append({
            "text":       text,
            "confidence": round(confidence, 3),
            "box":        box,
            "center_x":   round(sum(p[0] for p in box) / 4),
            "center_y":   round(sum(p[1] for p in box) / 4),
        })

    # 由上到下、由左到右排序（模擬人眼讀圖順序）
    texts.sort(key=lambda t: (t["center_y"] // 30, t["center_x"]))

    # 存成 JSON 方便 debug
    out_path = Path("output") / "ocr_result.json"
    out_path.parent.mkdir(exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(texts, f, indent=2, ensure_ascii=False)

    # Terminal 預覽
    print(f"  ✓ 共辨識出 {len(texts)} 個文字區塊")
    print(f"  ✓ 完整結果已存至：{out_path}")
    print(f"\n  前 15 筆預覽：")
    print(f"  {'信心值':>6}  {'文字':<35}  座標")
    print(f"  {'─'*6}  {'─'*35}  ────────────")
    for t in texts[:15]:
        print(f"  [{t['confidence']:.2f}]  {t['text']:<35}  ({t['center_x']:4d}, {t['center_y']:4d})")
    if len(texts) > 15:
        print(f"  ... 共 {len(texts)} 筆")

    return texts


def load_ocr_cache(cache_path: str = "output/ocr_result.json") -> list[dict]:
    """
    從快取讀取 OCR 結果（跳過重新辨識，節省時間）。
    """
    with open(cache_path, encoding="utf-8") as f:
        return json.load(f)


# ── 單獨執行測試 ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from config import cfg
    cfg.validate()

    img_path = "output/page_00.png"
    if not Path(img_path).exists():
        print(f"找不到 {img_path}，請先執行 pdf_to_image.py")
        sys.exit(1)

    texts = run_ocr(img_path)
    print(f"\n完成！共 {len(texts)} 個文字區塊")
