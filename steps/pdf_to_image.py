"""
pdf_to_image.py
─────────────────────
Step 1：PDF → PNG 圖片

輸入：PDF 路徑、頁碼（0-based）、DPI
輸出：PNG 圖片路徑（存在 output/ 目錄）
"""

import io
import sys
from pathlib import Path

import fitz          # PyMuPDF
from PIL import Image


def pdf_to_image(pdf_path: str, page_index: int, dpi: int = 200) -> str:
    """
    將 PDF 指定頁面轉成 PNG 圖片。

    Args:
        pdf_path:   PDF 檔案路徑
        page_index: 頁碼（0-based）
        dpi:        輸出解析度，預設 200 DPI
                    原始 72 DPI → 放大約 2.8x，顯著提升 OCR 準確率

    Returns:
        輸出圖片的檔案路徑（str）
    """
    print(f"\n[Step 1] PDF → 圖片")
    print(f"  檔案：{pdf_path}")
    print(f"  頁碼：第 {page_index + 1} 頁（index={page_index}）")
    print(f"  DPI ：{dpi}")

    pdf_file = Path(pdf_path)
    if not pdf_file.exists():
        print(f"  ✗ 找不到 PDF：{pdf_path}")
        sys.exit(1)

    doc  = fitz.open(str(pdf_file))
    total_pages = len(doc)

    if page_index >= total_pages:
        print(f"  ✗ 頁碼超出範圍（PDF 共 {total_pages} 頁，index 0~{total_pages-1}）")
        doc.close()
        sys.exit(1)

    page = doc[page_index]

    # 縮放矩陣：dpi / 72 = 放大倍率
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=mat, alpha=False)

    # 轉成 PIL Image（方便後續處理）
    img_bytes = pix.tobytes("png")
    img = Image.open(io.BytesIO(img_bytes))

    # 輸出路徑
    out_dir = Path("output")
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"page_{page_index:02d}.png"
    img.save(str(out_path))

    print(f"  ✓ 圖片尺寸：{img.width} x {img.height} px")
    print(f"  ✓ 已儲存至：{out_path}")
    print(f"     （可用圖片瀏覽器開啟，確認文字清晰度）")

    doc.close()
    return str(out_path)


# ── 單獨執行測試 ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    from config import cfg
    cfg.validate()
    out = pdf_to_image(cfg.pdf_path, cfg.pdf_page, cfg.pdf_dpi)
    print(f"\n完成！圖片路徑：{out}")
