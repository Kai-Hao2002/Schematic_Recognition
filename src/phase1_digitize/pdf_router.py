import fitz  # PyMuPDF

class PDFRouter:
    def __init__(self):
        # 定義需要排除的關鍵字 (例如 Revision History, Blank Page)
        self.exclude_keywords = ["revision history", "table of contents", "notes"]

    def get_schematic_pages(self, pdf_path: str) -> list[int]:
        """掃描 PDF，回傳真正包含電路圖的頁碼清單 (0-indexed)"""
        valid_pages = []
        doc = fitz.open(pdf_path)
        
        for page_num in range(len(doc)):
            page = doc[page_num]
            text = page.get_text("text").lower()
            
            # 簡易過濾邏輯：如果有排除關鍵字則跳過
            if any(kw in text for kw in self.exclude_keywords):
                continue
                
            # 可以加入更嚴謹的判斷，例如是否有足夠多的元件代號 (Rxxx, Cxxx, Uxxx)
            valid_pages.append(page_num)
            
        doc.close()
        return valid_pages