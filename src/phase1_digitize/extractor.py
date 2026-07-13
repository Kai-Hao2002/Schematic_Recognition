import fitz

class SchematicExtractor:
    def extract_text_and_bbox(self, pdf_path: str, page_num: int) -> list[dict]:
        """萃取指定頁面的文字與 Bounding Box 絕對座標"""
        doc = fitz.open(pdf_path)
        page = doc[page_num]
        
        extracted_data = []
        # get_text("words") 會回傳 (x0, y0, x1, y1, word, block_no, line_no, word_no)
        words = page.get_text("words")
        
        for w in words:
            text = w[4].strip()
            # 簡單過濾雜訊
            if len(text) < 2:
                continue
                
            extracted_data.append({
                "text": text,
                "bbox": (w[0], w[1], w[2], w[3])
            })
            
        doc.close()
        return extracted_data