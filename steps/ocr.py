import json
from pathlib import Path
import fitz 
from PIL import Image, ImageDraw, ImageFont

def run_ocr(pdf_path: str, page_index: int = 0) -> list[dict]:
    print(f"\n[Step 2] PyMuPDF 向量文字萃取與圖片標註 (Set-of-Mark)")
    print(f"  來源：{pdf_path} (第 {page_index+1} 頁)")

    doc = fitz.open(pdf_path)
    page = doc[page_index]
    
    # 1. 擷取向量文字與座標
    blocks = page.get_text("dict")["blocks"]
    
    texts = []
    id_counter = 1
    
    # 設定縮放比例，這裡以 200 DPI 為例 (200/72 = 2.777)
    # 這個比例必須和 pdf_to_image.py 的 DPI 縮放一致，才能確保畫框畫在對的地方
    scale = 200 / 72.0 
    
    for b in blocks:
        if b.get("type", -1) == 0:  # text block
            for l in b["lines"]:
                for s in l["spans"]:
                    text = s["text"].strip()
                    # 過濾掉太短的雜訊，保留有意義的文字
                    if len(text) < 2 and text.upper() not in ["U", "R", "C", "L", "Y", "D", "Q"]:
                        continue
                    
                    # 取得原始座標並乘上 DPI 縮放比例
                    bbox = s["bbox"]
                    scaled_box = [
                        [bbox[0] * scale, bbox[1] * scale],
                        [bbox[2] * scale, bbox[1] * scale],
                        [bbox[2] * scale, bbox[3] * scale],
                        [bbox[0] * scale, bbox[3] * scale]
                    ]
                    
                    texts.append({
                        "id": id_counter,
                        "text": text,
                        "confidence": 1.0, # 向量文字準確率 100%
                        "box": scaled_box,
                        "center_x": round(((bbox[0] + bbox[2]) / 2) * scale),
                        "center_y": round(((bbox[1] + bbox[3]) / 2) * scale),
                        "font_size": s["size"]
                    })
                    id_counter += 1

    print(f"  ✓ 成功從向量 PDF 萃取 {len(texts)} 個文字區塊！")

    # 2. 畫在圖片上 (Set-of-Mark)
    # 這裡我們假設 Step 1 輸出的圖片叫做 output/page_00.png
    img_path = f"output/page_{page_index:02d}.png"
    if Path(img_path).exists():
        img = Image.open(img_path).convert("RGB")
        draw = ImageDraw.Draw(img)
        
        for t in texts:
            # 畫紅框
            box = t["box"]
            xy = [(p[0], p[1]) for p in box]
            xy.append(xy[0])
            draw.line(xy, fill="red", width=2)
            
            # 畫 ID 標籤
            txt = f"[{t['id']}]"
            x0, y0 = box[0]
            draw.rectangle([x0, y0 - 15, x0 + 25, y0], fill="white")
            draw.text((x0 + 2, y0 - 14), txt, fill="red")

        annotated_path = Path("output") / f"page_{page_index:02d}_annotated.png"
        img.save(annotated_path)
        print(f"  ✓ 標註完成！已儲存標註圖片至：{annotated_path}")

    # 3. 儲存 JSON
    out_path = Path("output") / "ocr_result.json"
    out_path.parent.mkdir(exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(texts, f, indent=2, ensure_ascii=False)

    return texts

def load_ocr_cache(cache_path: str = "output/ocr_result.json") -> list[dict]:
    with open(cache_path, encoding="utf-8") as f:
        return json.load(f)