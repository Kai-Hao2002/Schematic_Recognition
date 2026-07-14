# i.MX 93 Hardware-Software Co-Design Analyzer (WNC)

## 專案簡介

本專案旨在協助硬體版本導入、客製板 bring-up 與 BSP porting 時，快速理解電路圖所代表的系統架構，並檢查現有 source code 是否符合該硬體設計需求。

系統可讀取 WNC 客製版電路圖 PDF，結合 IC datasheet、BSP 文件、Linux Device Tree binding、U-Boot 文件與 driver knowledge，建立該板子的 **System Plan（系統規劃）**。接著系統會掃描指定的 Linux / U-Boot / BSP source code，將「系統規劃中的預期軟體配置」與「source code 目前實作狀態」進行比對，最後產生需要新增、修改、移除、保留或人工確認的建議。

本系統同時支援兩種使用模式：

1. **單板分析模式（Single-board Planning Mode）**  
   沒有公版電路圖、沒有 baseline netlist 時，只使用 WNC 版電路圖與 source code，依照 IC datasheet 建立系統規劃並檢查 source code。

2. **差異分析模式（Baseline Diff Mode）**  
   若有公版 EVK 電路圖與 WNC 客製版電路圖，可先比對兩份電路圖差異，再依照差異產生系統規劃與 source code gap analysis。

---

## 核心目標

本系統希望達成以下流程：

```text
WNC Schematic PDF
    + IC Datasheets / BSP Docs / DT Bindings
    + Source Code
        ↓
AI / rule-based 電路圖理解
        ↓
System Plan 產生
        ↓
Source Code Inventory 建立
        ↓
System Plan vs Source Code 比對
        ↓
產生 matched / add / modify / remove / review_required / blocked 建議
```

也就是：

- 先看懂電路圖與 IC datasheet，建立硬體系統應該如何被軟體描述。
- 再檢查 source code 是否已經符合該系統規劃。
- 最後產生需要調整的軟體項目，例如 Device Tree、Pinmux、Kernel Config、U-Boot、driver enablement、unused node disable 等。

---

## 系統支援情境

### 情境 A：只有 WNC 電路圖與 source code

適用於：

- 沒有公版 EVK 電路圖。
- 沒有 baseline netlist。
- 每次專案的 WNC 電路圖都可能不同。
- 每次 source code 也可能是不同 BSP branch / customer branch。

系統流程：

```text
WNC schematic PDF
    ↓
Phase 1: 電路圖數位化
    ↓
WNC netlist / hardware inventory
    ↓
Phase 2A: 單板硬體功能辨識
    ↓
board_hardware_inventory.json
    ↓
Phase 3: Datasheet / BSP / Binding RAG
    ↓
knowledge_index.json
    ↓
Phase 4: System Plan 產生
    ↓
system_plan.json
    ↓
Phase 5: Source Code 掃描
    ↓
source_code_inventory.json
    ↓
Phase 6: Source Code Audit
    ↓
source_code_audit_report.json
software_tasks.json
```

### 情境 B：有公版與 WNC 電路圖

適用於：

- 有 NXP EVK 或前一版硬體作為 baseline。
- 需要知道 WNC 客製版相對公版多了什麼、少了什麼、改了什麼。

系統流程：

```text
Baseline schematic PDF + WNC schematic PDF
    ↓
Phase 1: 電路圖數位化
    ↓
baseline_netlist.json + wnc_netlist.json
    ↓
Phase 2B: 全域拓樸合併與比對
    ↓
hw_diff_report.json
    ↓
Phase 3: Datasheet / BSP / Binding RAG
    ↓
knowledge_index.json
    ↓
Phase 4: System Plan 產生
    ↓
system_plan.json
    ↓
Phase 5: Source Code 掃描
    ↓
source_code_inventory.json
    ↓
Phase 6: Source Code Audit
    ↓
source_code_audit_report.json
software_tasks.json
```

---

## 系統架構

### Phase 1 — 電路圖數位化與硬體資訊抽取

目標：從 WNC 電路圖 PDF 中抽取可供後續分析的硬體資訊。

功能：

- 解析 schematic PDF 中的文字、net label、component reference、power rail、connector、IC part number。
- 使用 PyMuPDF 抽取 PDF vector/text 資訊。
- 使用 Set-of-Mark 標註圖片，輔助 Vision LLM 理解密集頁面。
- 支援 dense page slicing，降低大型 schematic page 解析失敗率。
- 分離：
  - `label_only_nets`
  - `connection_inferred_nets`
  - `power_rails`
  - `components`
  - `part_number_hints`
  - `review_required_items`
- 自動排除 Cover、Block Diagram、Power Tree、History、IOMUX reference table 等非 electrical netlist 頁面。

輸出：

```text
data/output/{board}_netlist.json
data/output/{board}_review_report.json
```

---

### Phase 2A — 單板硬體功能辨識（Single-board Hardware Inventory）

目標：在沒有公版電路圖時，直接從 WNC 電路圖建立硬體功能 inventory。

功能：

- 從 WNC netlist 中辨識系統功能區塊，例如：
  - WiFi / BT / RF
  - eMMC / SD / SDIO / USDHC
  - USB / Type-C / VBUS
  - PMIC / regulator / power rails
  - battery charger
  - PCIe connector exposure
  - Ethernet
  - CAN / UART / SPI / I2C
  - MIPI / CSI / DSI / LVDS
  - DDR / LPDDR
  - reset / boot strap / power management
- 將電路圖中的 IC part number 與 datasheet 需求建立關聯。
- 區分：
  - SoC-connected interface
  - module-side / connector-side exposure
  - power rail / supply relationship
  - review-only evidence
  - implementation candidate

輸出：

```text
data/output/board_hardware_inventory.json
```

---

### Phase 2B — Baseline Diff 硬體差異比對（可選）

目標：當存在公版或前一版電路圖時，比對 baseline 與 WNC 版硬體差異。

功能：

- 將多頁 netlist flatten 成全域：
  - `components`
  - `net_inventory`
  - `topology`
  - `power_rails`
- 使用 DeepDiff 或 rule-based comparison 比對 baseline 與 WNC。
- 避免把 label-only、part number、package code、DNU/NC/RFU 等污染當成 topology diff。
- 輸出分類後的差異：
  - high confidence
  - review required
  - renumbering suspected
  - reference only
  - normalization details

輸出：

```text
data/output/hw_diff_report.json
```

---

### Phase 3 — Datasheet / BSP / Binding RAG 知識建模

目標：載入 IC datasheet 與 BSP 相關文件，讓系統知道硬體功能應該如何對應到軟體實作。

可載入資料：

```text
data/knowledge/datasheets/
data/knowledge/bsp_docs/
data/knowledge/device_tree_bindings/
data/knowledge/module_docs/
data/knowledge/uboot_docs/
```

文件類型範例：

- i.MX93 Reference Manual
- i.MX93 Linux BSP User Guide
- NXP EVK DTS / DTSI
- Linux Device Tree bindings
- U-Boot board porting guide
- PMIC datasheet，例如 PCA9452
- charger datasheet，例如 BQ25180
- WiFi / BT module datasheet
- eMMC datasheet
- USB Type-C / TCPC datasheet
- DDR / LPDDR initialization notes

功能：

- 將文件切 chunk 並建立 RAG index。
- 對每種硬體功能建立軟體需求摘要，例如：
  - required DTS node
  - required compatible string
  - required / optional DTS properties
  - regulator supplies
  - clocks
  - reset GPIO
  - interrupt GPIO
  - wakeup source
  - kernel config symbol
  - U-Boot / SPL requirement
  - driver file or subsystem
- 對每個資料來源保留引用資訊，方便追蹤依據。

輸出：

```text
data/output/knowledge_index.json
data/output/rag_chunks.json
```

---

### Phase 4 — System Plan 產生

目標：根據 WNC 電路圖、IC datasheet 與 BSP knowledge，建立該板子的系統規劃。

System Plan 是本系統的核心中間層，用來描述：

> 這塊板子根據電路圖與 IC datasheet，軟體理論上應該支援哪些功能、哪些 bus、哪些 power supplies、哪些 DTS node、哪些 kernel config，以及哪些項目仍需人工確認。

輸入：

單板模式：

```text
{board}_netlist.json
board_hardware_inventory.json
knowledge_index.json
```

差異模式：

```text
hw_diff_report.json
knowledge_index.json
```

輸出：

```text
data/output/system_plan.json
```

System Plan 範例：

```json
{
  "schema": "system-plan-v1",
  "board": "WNC_CUSTOM_BOARD",
  "analysis_mode": "single_board",
  "functions": [
    {
      "id": "IF-WIFI-001",
      "domain": "wireless_wifi_bt_rf",
      "function": "WiFi/BT module",
      "hardware_status": "present",
      "soc_connection_status": "needs_confirmation",
      "evidence_strength": "likely",
      "related_components": [],
      "related_nets": [
        "WIFI_1V8",
        "WIFI_3V3",
        "SDIO_HOST_WAKE",
        "SDIO_DEV_WAKE"
      ],
      "expected_software": {
        "device_tree_nodes": [
          "&usdhc3",
          "wifi module node",
          "bluetooth uart node",
          "reg_wifi_3v3",
          "reg_wifi_1v8"
        ],
        "kernel_configs": [
          "CONFIG_CFG80211",
          "CONFIG_MAC80211",
          "CONFIG_RFKILL",
          "CONFIG_BT",
          "CONFIG_BT_HCIUART"
        ],
        "uboot_requirements": [],
        "driver_requirements": [
          "WiFi module driver",
          "BT HCI UART support"
        ]
      },
      "missing_information": [
        "Confirm SDIO or PCIe host interface",
        "Confirm WiFi module part number",
        "Confirm reset/wakeup GPIO polarity",
        "Confirm power sequence"
      ],
      "actionability": "review_required"
    }
  ]
}
```

---

### Phase 5 — Source Code 掃描與 Inventory 建立

目標：掃描指定 source code，建立目前軟體實作狀態的結構化 inventory。

支援 source code 類型：

- Linux kernel source
- NXP BSP tree
- U-Boot source
- Device Tree source
- defconfig / Kconfig
- driver source
- board-specific patch folder

掃描內容：

- DTS / DTSI：
  - node label，例如 `&usdhc3`, `&usbotg1`, `&i2c1`
  - `status = "okay"` / `status = "disabled"`
  - `compatible`
  - `reg`
  - `interrupts`
  - `reset-gpios`
  - `wakeup-source`
  - `pinctrl-*`
  - `vmmc-supply`, `vqmmc-supply`, `vin-supply`
- Kernel config：
  - enabled / disabled `CONFIG_*`
- U-Boot：
  - board config
  - SPL / DDR init
  - eMMC boot config
  - environment / bootcmd
- Driver source：
  - compatible string
  - Kconfig symbol
  - Makefile inclusion

輸出：

```text
data/output/source_code_inventory.json
```

---

### Phase 6 — System Plan vs Source Code Audit

目標：使用 `system_plan.json` 對照 `source_code_inventory.json`，找出 source code 目前符合哪些項目，以及哪些地方需要新增、修改、移除或人工確認。

輸出分類：

| 分類 | 說明 |
|---|---|
| `matched_items` | source code 已符合 system plan |
| `add_items` | system plan 需要，但 source code 中找不到 |
| `modify_items` | source code 有相關內容，但 property、status、config 或 binding 不符合 |
| `remove_items` | source code 中存在，但依照 system plan 應移除或 disable |
| `review_required_items` | 需要 schematic / datasheet / BOM / BSP spec 人工確認 |
| `blocked_items` | 缺少必要資訊，目前無法判斷 |

輸出：

```text
data/output/source_code_audit_report.json
data/output/software_tasks.json
```

Audit Report 範例：

```json
{
  "schema": "source-code-audit-v1",
  "summary": {
    "matched_count": 12,
    "add_count": 8,
    "modify_count": 5,
    "remove_count": 2,
    "review_required_count": 10,
    "blocked_count": 3
  },
  "results": [
    {
      "plan_id": "IF-WIFI-001",
      "domain": "wireless_wifi_bt_rf",
      "source_status": "partial_match",
      "matched_items": [
        "CONFIG_CFG80211 enabled",
        "CONFIG_MAC80211 enabled"
      ],
      "add_items": [
        "wifi module node",
        "wifi reset-gpios",
        "wifi wakeup interrupt"
      ],
      "modify_items": [
        {
          "target": "&usdhc3",
          "expected": "okay if SDIO WiFi confirmed",
          "actual": "disabled or missing",
          "reason": "WiFi SDIO host bus may require USDHC3"
        }
      ],
      "remove_items": [],
      "review_required_items": [
        "Confirm WiFi host interface from schematic and module datasheet",
        "Confirm GPIO polarity"
      ],
      "blocked_items": [
        "Missing WiFi module datasheet"
      ]
    }
  ]
}
```

---

### Phase 7 — Report / Jira Integration（可選）

目標：將 source code audit 結果整理成工程師可閱讀的報告或自動建立 Jira task。

輸出：

```text
data/output/software_tasks.json
data/output/software_tasks.md
data/output/software_tasks.docx
```

未來可整合：

- Jira REST API
- Teams / Outlook 通知
- 自動分派給 BSP / driver / hardware owner

---

## 目錄結構

```text
imx93_hw_analyzer/
├── .env
├── config.py
├── requirements.txt
├── README.md
├── data/
│   ├── raw/
│   │   └── schematics/
│   ├── interim/
│   ├── knowledge/
│   │   ├── datasheets/
│   │   ├── bsp_docs/
│   │   ├── device_tree_bindings/
│   │   ├── module_docs/
│   │   └── uboot_docs/
│   └── output/
│       ├── *_netlist.json
│       ├── *_review_report.json
│       ├── board_hardware_inventory.json
│       ├── hw_diff_report.json
│       ├── knowledge_index.json
│       ├── system_plan.json
│       ├── source_code_inventory.json
│       ├── source_code_audit_report.json
│       └── software_tasks.json
├── src/
│   ├── phase1_digitize/
│   │   ├── pdf_router.py
│   │   ├── extractor.py
│   │   ├── annotator.py
│   │   ├── vision.py
│   │   └── net_label_filter.py
│   ├── phase2_inventory/
│   │   ├── inventory_builder.py
│   │   └── hardware_classifier.py
│   ├── phase2_diff/
│   │   └── differ.py
│   ├── phase3_knowledge/
│   │   ├── document_loader.py
│   │   ├── chunker.py
│   │   ├── retriever.py
│   │   └── knowledge_builder.py
│   ├── phase4_system_plan/
│   │   ├── planner.py
│   │   ├── schemas.py
│   │   ├── evidence_mapper.py
│   │   └── validators.py
│   ├── phase5_source_scan/
│   │   ├── scanner.py
│   │   ├── dts_parser.py
│   │   ├── kconfig_parser.py
│   │   ├── defconfig_parser.py
│   │   ├── uboot_parser.py
│   │   └── driver_indexer.py
│   ├── phase6_code_audit/
│   │   ├── auditor.py
│   │   ├── matchers.py
│   │   ├── gap_analyzer.py
│   │   └── task_generator.py
│   └── phase7_report/
│       ├── report_writer.py
│       └── jira_client.py
├── main.py
├── run_inventory.py
├── run_diff.py
├── run_knowledge.py
├── run_system_plan.py
├── run_source_scan.py
├── run_code_audit.py
└── run_pipeline.py
```

---

## 安裝與環境準備

### 1. 建立 Python 虛擬環境

```bash
python -m venv venv
```

### 2. 啟動虛擬環境

Windows：

```powershell
.\venv\Scripts\activate
```

Linux / macOS：

```bash
source venv/bin/activate
```

### 3. 安裝依賴

```bash
pip install -r requirements.txt
```

### 4. 設定 `.env`

`.env` 需包含內部 Orion API 設定：

```text
ORION_BASE_URL=...
ORION_API_KEY=...
```

---

## 執行方式

## 模式一：只有 WNC 電路圖與 source code

### Step 1：電路圖數位化

```bash
python main.py data/raw/schematics/MIMX93-WNC-EVKB.pdf --output-name wnc_board
```

輸出：

```text
data/output/wnc_board_netlist.json
data/output/wnc_board_review_report.json
```

### Step 2：建立單板硬體 inventory

```bash
python run_inventory.py \
  --netlist data/output/wnc_board_netlist.json \
  --output data/output/board_hardware_inventory.json
```

### Step 3：建立 datasheet / BSP knowledge index

```bash
python run_knowledge.py \
  --knowledge-dir data/knowledge \
  --output data/output/knowledge_index.json
```

### Step 4：產生 System Plan

```bash
python run_system_plan.py \
  --mode single-board \
  --inventory data/output/board_hardware_inventory.json \
  --knowledge data/output/knowledge_index.json \
  --output data/output/system_plan.json
```

### Step 5：掃描 source code

```bash
python run_source_scan.py \
  --linux-root /path/to/linux-bsp \
  --uboot-root /path/to/u-boot \
  --board-name wnc_board \
  --output data/output/source_code_inventory.json
```

### Step 6：System Plan vs Source Code Audit

```bash
python run_code_audit.py \
  --system-plan data/output/system_plan.json \
  --source-inventory data/output/source_code_inventory.json \
  --audit-output data/output/source_code_audit_report.json \
  --tasks-output data/output/software_tasks.json
```

---

## 模式二：有 baseline 電路圖與 WNC 電路圖

### Step 1：分別產生 netlist

```bash
python main.py data/raw/schematics/MIMX93-EVKB.pdf --output-name evk
python main.py data/raw/schematics/MIMX93-WNC-EVKB.pdf --output-name wnc_board
```

### Step 2：產生 hardware diff report

```bash
python run_diff.py \
  --baseline data/output/evk_netlist.json \
  --custom data/output/wnc_board_netlist.json \
  --output data/output/hw_diff_report.json
```

### Step 3：建立 knowledge index

```bash
python run_knowledge.py \
  --knowledge-dir data/knowledge \
  --output data/output/knowledge_index.json
```

### Step 4：根據 diff 產生 System Plan

```bash
python run_system_plan.py \
  --mode baseline-diff \
  --diff data/output/hw_diff_report.json \
  --knowledge data/output/knowledge_index.json \
  --output data/output/system_plan.json
```

### Step 5：掃描 source code 並進行 audit

```bash
python run_source_scan.py \
  --linux-root /path/to/linux-bsp \
  --uboot-root /path/to/u-boot \
  --board-name wnc_board \
  --output data/output/source_code_inventory.json

python run_code_audit.py \
  --system-plan data/output/system_plan.json \
  --source-inventory data/output/source_code_inventory.json \
  --audit-output data/output/source_code_audit_report.json \
  --tasks-output data/output/software_tasks.json
```

---

## `software_tasks.json` 輸出內容

`software_tasks.json` 會依據 source code audit 結果產生工程任務。

每個 task 建議包含：

```json
{
  "id": "SW-001",
  "domain": "wireless_wifi_bt_rf",
  "task_type": "Device Tree / Driver Enablement Review",
  "title": "確認 WiFi/BT module source code support",
  "source_status": "partial_match",
  "matched_items": [],
  "add_items": [],
  "modify_items": [],
  "remove_items": [],
  "review_required_items": [],
  "blocked_items": [],
  "files_to_check": [],
  "suggested_changes": [],
  "priority": "P1",
  "confidence": 0.75,
  "review_required": true
}
```

---

## 設計原則

### 1. 先建立 System Plan，再檢查 source code

不建議直接把電路圖、datasheet 與 source code 全部丟給 LLM 產生修改建議。  
本系統採用：

```text
硬體 evidence → System Plan → Source Code Inventory → Audit Report → Tasks
```

這樣可提高可追蹤性與穩定性。

### 2. LLM 不直接決定最終實作

LLM 可協助：

- 理解電路圖區塊。
- 摘要 datasheet / binding。
- 補全 expected software requirements。
- 整理 audit report 說明。

但以下判斷應盡量由 rule-based / deterministic logic 執行：

- DTS node 是否存在。
- `status` 是否 okay / disabled。
- kernel config 是否存在或啟用。
- source file 是否包含 compatible string。
- U-Boot config 是否存在。

### 3. 保留 evidence strength 與 actionability

每個 System Plan item 應標示：

```text
evidence_strength: confirmed | likely | weak | connector_only | inventory_only
actionability: direct_change | review_required | blocked_until_confirmed
```

避免把不確定 evidence 誤升級為直接修改。

### 4. 支援不同專案、不同電路圖、不同 source code

系統不假設固定 page number、固定 board name、固定 source tree 或固定 EVK baseline。  
每次分析都可指定：

- schematic PDF
- board name
- Linux source root
- U-Boot source root
- knowledge directory
- output directory

### 5. Source code audit 必須可重現

所有 `add / modify / remove / matched` 建議都應能追溯到：

- System Plan item
- source file / node / config
- datasheet or binding source
- schematic evidence

---

## 目前限制

- PDF-derived netlist 不能取代 CAD-native netlist。
- Net label 出現不代表功能一定接通。
- Connector / module pin 出現不代表 SoC interface 一定啟用。
- IC part number 出現不代表 driver 一定存在於目前 BSP。
- Datasheet 與 binding 若未載入，System Plan 只能產出 review checklist，無法產生完整實作規格。
- Source code scanner 第一版可能只能支援 DTS / DTSI / defconfig / Kconfig / U-Boot config 的部分解析。
- DDR、PMIC power sequence、WiFi power-on sequence、Type-C role switch 等仍需 datasheet 與 board bring-up 經驗確認。

---

## 後續開發重點

1. 完成 single-board hardware inventory。
2. 定義穩定的 `system_plan.json` schema。
3. 建立 datasheet / BSP / binding RAG index。
4. 建立 DTS / Kconfig / U-Boot source scanner。
5. 建立 System Plan vs Source Code deterministic matcher。
6. 將 audit result 轉成可讀的 `software_tasks.json` / Markdown / Word report。
7. 加入 Jira integration。
8. 加入 regression test，確保不同 WNC 電路圖與不同 source tree 都能穩定分析。

---

## 典型輸出解讀

### `matched_items`

代表 source code 已符合系統規劃，例如：

```text
CONFIG_MMC enabled
&usdhc2 node exists
PCA9452 regulator node exists
```

### `add_items`

代表硬體系統規劃需要，但 source code 找不到，例如：

```text
Add bq25180@<addr> charger node
Add wifi wakeup interrupt GPIO
Add reg_wifi_3v3 fixed regulator
```

### `modify_items`

代表 source code 已有相關內容，但設定可能不符合，例如：

```text
Change &usdhc3 status from disabled to okay if SDIO WiFi confirmed
Update vmmc/vqmmc supply phandle
Update pinctrl drive strength according to datasheet
```

### `remove_items`

代表 source code 啟用了 WNC 未使用或不應啟用的功能，例如：

```text
Disable unused MIPI CSI node
Disable unused DSI panel endpoint
Remove stale EVK-only peripheral node
```

### `review_required_items`

代表目前 evidence 不足，需人工確認，例如：

```text
Confirm BQ25180 I2C address 0x6a or 0x6b
Confirm PCIe lanes are connected to SoC host side
Confirm WiFi module host interface
```

### `blocked_items`

代表缺少必要資料，暫時不能判斷，例如：

```text
Missing WiFi module datasheet
Missing WNC BOM
Missing CAD-native netlist
Missing BSP branch information
```

---

## 結論

本系統目標不是單純產生 schematic diff，也不是直接讓 LLM 猜 source code 要改什麼，而是建立一條可追蹤的工程分析流程：

```text
WNC 電路圖
+ IC datasheet / BSP knowledge
+ source code
    ↓
System Plan
    ↓
Source Code Audit
    ↓
Add / Modify / Remove / Review 建議
```

透過此流程，即使沒有公版電路圖，也能針對每次不同的 WNC 電路圖與 source code，自動建立該板子的系統規劃，並檢查目前 source code 與硬體設計之間的落差，協助 BSP / driver / firmware team 快速掌握需要調整的工作項目。
