# Schematic AI MVP — 快速上手

## 環境需求

- Python 3.9+
- OpenAI API Key（GPT-4o 權限）

---

## 安裝步驟

```bash
# 建議用虛擬環境
py -3.10 -m venv venv
.\venv\Scripts\activate

# 安裝依賴
pip install -r requirements.txt
```

> **注意**：PaddleOCR 第一次執行會自動下載語言模型（約 100MB），需要網路連線。

---

## 執行方式

```bash
python schematic_mvp.py \
    --pdf   your_schematic.pdf \
    --page  0 \
    --dpi   200 \
    --api-key  sk-xxxxxxxxxxxxxxxx \
    --output   netlist_output.json
```

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--pdf` | PDF 電路圖路徑（必填） | — |
| `--page` | 頁碼，0-based（第 1 頁 = 0） | `0` |
| `--dpi` | 轉圖解析度，越高越清晰但越慢 | `200` |
| `--api-key` | OpenAI API Key | — |
| `--output` | 輸出 JSON 檔名 | `netlist_output.json` |

---

## 執行流程說明

```
Step 1  PDF → PNG
        PyMuPDF 將指定頁面轉成高解析度圖片（存為 schematic_page.png）
        可用眼睛確認圖片是否清晰

Step 2  PaddleOCR
        辨識圖片中所有文字區塊，包含 Net Name、元件代號、標注文字
        輸出：文字、信心值、座標

Step 3  GPT-4o Vision
        輸入：原圖 + OCR 文字清單
        任務：推理元件連接關係
        輸出：Netlist JSON（元件、Net、電源軌）

Step 4  評估報告
        計算 OCR 文字被 LLM 採用的覆蓋率
        ≥ 80%：可行，繼續推進
        60~80%：調整 Prompt
        < 60%：提升圖片解析度（加 Real-ESRGAN）
```

---

## 輸出格式（netlist_output.json）

```json
{
  "metadata": {
    "ocr_count": 87,
    "ocr_texts": ["PMIC", "VDD_CORE", "U1", "R12", ...]
  },
  "netlist": {
    "page_description": "PMIC power management circuit for i.MX SoC",
    "components": [
      {
        "ref": "U1",
        "type": "PMIC",
        "description": "Main power management IC",
        "pins": [
          {
            "pin": "VIN",
            "net": "VDD_5V",
            "direction": "power",
            "connected_to": [{"ref": "C1", "pin": "1"}]
          }
        ]
      }
    ],
    "nets": [
      {
        "name": "VDD_CORE",
        "type": "power",
        "members": [{"ref": "U1", "pin": "VOUT1"}, {"ref": "U2", "pin": "VDD"}]
      }
    ],
    "power_rails": [
      {
        "name": "VDD_CORE",
        "voltage": "0.9V",
        "source": "U1",
        "loads": ["U2", "U3"]
      }
    ],
    "confidence_notes": "R12 connection to net UART1_RX uncertain due to image resolution"
  }
}
```

---

## 常見問題

### PaddleOCR 安裝失敗
```bash
# 如果 pip install paddlepaddle 失敗，改用：
pip install paddlepaddle -i https://mirror.baidu.com/pypi/simple
```

### GPT-4o 回傳非 JSON
腳本已加入自動清理 markdown fences 的邏輯，若仍失敗請查看 `netlist_output.json` 中的 `raw_response` 欄位。

### 圖片太模糊，OCR 效果差
將 `--dpi` 提高至 `300`，或在 Step 1 後加入 Real-ESRGAN 超解析處理。

---

## 下一步（MVP 驗證後）

1. 對 3~5 頁電路圖重複執行，確認各頁覆蓋率
2. 針對 DDR / WiFi RF 等高密度頁面加入 Real-ESRGAN
3. 建立 `netlist_old.json` vs `netlist_new.json` 的 Diff 腳本（Phase 2）
4. 串接 Jira API 自動建立 Test Case（Phase 3）

額外注意:
請打開這個檔案： C:\Users\26005286\Documents\Schematic_Recognition\venv\lib\site-packages\paddleocr\ppocr\utils\network.py

def download_with_progressbar(url, save_path):
    response = requests.get(url, stream=True)
    ...

改成

def download_with_progressbar(url, save_path):
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning) # 關閉煩人的警告
    response = requests.get(url, stream=True, verify=False) # 加上 verify=False
    ...