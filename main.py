import os
import json
from config import Config
from src.phase1_digitize.pdf_router import PDFRouter
from src.phase1_digitize.extractor import SchematicExtractor
from src.phase1_digitize.annotator import SetOfMarkAnnotator
from src.phase1_digitize.vision import LLMVisionParser

def run_phase1_digitization(pdf_path: str, output_name: str):
    print(f"🚀 開始解析電路圖: {pdf_path}")
    
    # 1. 路由：找出有效的電路圖頁面
    router = PDFRouter()
    valid_pages = router.get_schematic_pages(pdf_path)
    print(f"✅ 找到 {len(valid_pages)} 頁有效電路圖")
    
    extractor = SchematicExtractor()
    annotator = SetOfMarkAnnotator()
    vision = LLMVisionParser()
    
    full_netlist = {"pages": {}}
    
    for page_num in valid_pages:
        print(f"  處理第 {page_num} 頁...")
        
        # 2. 萃取文字與座標
        elements = extractor.extract_text_and_bbox(pdf_path, page_num)
        
        # 3. 繪製 Set-of-Mark 圖片
        marked_img_path = annotator.render_and_mark(pdf_path, page_num, elements)
        
        # 4. LLM 視覺推理
        page_netlist = vision.parse_to_netlist(marked_img_path, elements)
        full_netlist["pages"][f"page_{page_num}"] = page_netlist
        
    # 儲存最終結果
    output_path = os.path.join(Config.OUTPUT_DIR, f"{output_name}_netlist.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(full_netlist, f, indent=4)
        
    print(f"🎉 解析完成！結果已儲存至 {output_path}")
    return full_netlist

if __name__ == "__main__":
    # 測試執行
    evk_pdf = os.path.join(Config.RAW_DIR, "MIMX93-WNC-EVKB.pdf")
    if os.path.exists(evk_pdf):
        run_phase1_digitization(evk_pdf, "evk")
    else:
        print(f"請將測試 PDF 放入 {evk_pdf}")