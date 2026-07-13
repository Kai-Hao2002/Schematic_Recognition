# i.MX 93 Hardware-Software Co-Design Analyzer (WNC)

## 專案簡介
本專案旨在解決硬體版本迭代時，軟硬體同步分析耗時且容易遺漏的痛點。透過導入 AI 技術，系統能自動讀取、解析並比對 NXP i.MX 93 公版 (EVK) 與客製化板端 (WNC) 的電路圖 (Schematic PDF)，自動辨識硬體差異，並結合 RAG (檢索增強生成) 推論出需要修改的軟體底層模組 (Device Tree, Driver, U-Boot 等)，最終可自動生成對應的 Jira 任務票，實現軟硬體協同開發的自動化。

## 系統架構 (Four Phases)

1.  **Phase 1 — 電路圖精準數位化 (Digitization)**
    *   透過 PyMuPDF 解析 Vector PDF，精準萃取 Net Name、元件代號與座標。
    *   運用 Set-of-Mark (SoM) 視覺標註技術，在原圖繪製 Bounding Box 與 ID。
    *   交由 Vision LLM (Orion API) 進行視覺推理，輸出高度結構化的 Netlist JSON。
2.  **Phase 2 — 全域拓樸合併與比對 (Diffing)**
    *   將單頁 Netlist 扁平化 (Flatten) 為全域拓樸結構。
    *   使用 `deepdiff` 精準比對公版與客製版的拓樸差異，產出 `hw_diff_report.json`。
3.  **Phase 3 — 規格書增強與軟體影響評估 (RAG & Impact Analysis)**
    *   載入 i.MX 93 BSP 領域知識。
    *   將硬體差異報告送交 LLM 進行架構推理，自動規劃 Device Tree 修改、Pinmux 設定與 Kernel Config 調整等軟體任務。
    *   產出結構化的 `software_tasks.json`。
4.  **Phase 4 — 自動化任務分派 (Jira Integration)** *(尚未實作)*
    *   透過 Jira REST API 自動為軟體工程師建立任務票。

## 目錄結構
```text
imx93_hw_analyzer/
├── .env                    # 環境變數 (需包含 Orion API Key)
├── config.py               # 全域配置與路徑設定
├── requirements.txt        # 依賴套件
├── data/
│   ├── raw/                # 原始 PDF 存放區
│   ├── interim/            # Set-of-Mark 圖片存放區
│   ├── knowledge/          # RAG 知識庫 (如 imx93_bsp_guide.txt)
│   └── output/             # 產出的 JSON 報告 (Netlist, Diff, Tasks)
├── src/
│   ├── phase1_digitize/
│   │   ├── pdf_router.py
│   │   ├── extractor.py
│   │   ├── annotator.py
│   │   └── vision.py
│   ├── phase2_diff/
│   │   └── differ.py
│   ├── phase3_rag/
│   │   └── analyzer.py
├── main.py                 # 執行 Phase 1
├── run_diff.py             # 執行 Phase 2
└── run_phase3.py           # 執行 Phase 3
```
## 安裝與執行
環境準備
1. 建立 Python 虛擬環境: ```bash python -m venv venv```
2. 啟動虛擬環境: ```bash.\venv\Scripts\activate (Windows)```
3. 安裝依賴: ```bash pip install -r requirements.txt ```
4. 設定 .env 檔案，填入內部 Orion API Key。

## 執行流程
1. 執行 Phase 1: 將 PDF 放入 data/raw/，執行 python main.py，將產出 {board}_netlist.json。
2. 執行 Phase 2: 執行 python run_diff.py，比對兩份 Netlist 產出 hw_diff_report.json。
3. 執行 Phase 3: 執行 python run_phase3.py，讀取差異並產出 software_tasks.json。
