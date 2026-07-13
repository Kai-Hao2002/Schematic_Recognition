import fitz
import os
from config import Config

class SetOfMarkAnnotator:
    def render_and_mark(self, pdf_path: str, page_num: int, elements: list[dict]) -> str:
        """
        將 PDF 轉為圖片，並在圖片上繪製 Set-of-Mark (紅框 + ID)
        回傳標註後的圖片路徑
        """
        doc = fitz.open(pdf_path)
        page = doc[page_num]
        
        # 設定渲染解析度 (DPI=300)
        zoom = 300 / 72
        mat = fitz.Matrix(zoom, zoom)
        
        # 直接利用 PyMuPDF 在 PDF 記憶體物件上畫框 (比轉成 PIL 畫框更快更準)
        for idx, item in enumerate(elements):
            rect = fitz.Rect(item["bbox"])
            # 畫紅框
            page.draw_rect(rect, color=(1, 0, 0), width=1.5)
            # 標上 ID
            page.insert_text((rect.x0, rect.y0 - 2), f"[{idx}]", fontsize=8, color=(1, 0, 0))
            
            # 將 ID 寫回 item，方便後續對照
            item["som_id"] = f"[{idx}]"
            
        pix = page.get_pixmap(matrix=mat)
        output_path = os.path.join(Config.INTERIM_DIR, f"page_{page_num}_marked.png")
        pix.save(output_path)
        
        doc.close()
        return output_path