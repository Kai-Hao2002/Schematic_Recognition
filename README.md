# i.MX 93 Hardware-Software Co-Design Analyzer (WNC)

## 專案簡介

本專案用於協助硬體版本導入、WNC 客製板 bring-up 與 BSP porting。系統比較 **baseline/reference board** 與 **WNC 客製板**的 CAD-native netlist，識別可信的硬體差異，再結合 datasheet、BSP 文件、Linux Device Tree binding、U-Boot 文件與 source code，產生可追溯的軟體調整建議。

本專案的主要輸入為兩端板子的 PST netlist bundle：

```text
pstxnet.dat     # net 與 component pin 的連接關係
pstxprt.dat     # component reference 與 primitive / hierarchy 資訊
pstchip.dat     # primitive、pin、part number、value、class 等 metadata
```

---

## 核心目標

```text
Baseline CAD netlist bundle + WNC CAD netlist bundle
        ↓
Phase 1：Deterministic Netlist Parse / Normalize / Validate
        ↓
baseline_hardware_graph.json + wnc_hardware_graph.json
        ↓
Phase 2：Deterministic Graph Diff
        ↓
hw_diff_report.json
        ↓
Phase 3：Datasheet / BSP / Binding Knowledge
        ↓
knowledge_index.json
        ↓
Phase 4：System Plan
        ↓
system_plan.json
        ↓
Phase 5：Source Code Inventory
        ↓
source_code_inventory.json
        ↓
Phase 6：System Plan vs Source Code Audit
        ↓
matched / add / modify / remove / review_required / blocked
```

分析原則：

- 以 baseline 與 WNC 板之間的**可追溯硬體差異**為起點。
- 以 CAD netlist 作為 component、pin 與 net connectivity 的權威來源。
- 以 deterministic logic 執行 netlist parse、normalization、validation、graph diff、DTS/Kconfig/U-Boot/source code audit。
- LLM 僅用於 datasheet / binding 摘要、功能語意解釋、System Plan 輔助與報告敘述；不可猜測或覆寫 CAD connectivity。
- 對證據不足、兩端版本不一致或軟體影響無法可靠推導的項目保留人工確認。

---

# 輸入模式


baseline 與 WNC 客製板均具完整的 PST netlist bundle。

```text
Baseline PST bundle ─┐
                     ├─→ Parse / Normalize / Validate → Graph Diff
WNC PST bundle ──────┘
```

優點：

- pin-to-net connectivity 來自 CAD 匯出，而非圖面辨識。
- 結果 deterministic、可重現，適合 CI、regression test 與批次板版比較。
- 避免 PDF 中的跨頁連線、junction、線路交疊、文字位置或 Vision 辨識誤差。
- 直接解決「元件可找出、但元件間連線準確度不高」的問題。


---

# 系統架構

## 共用產物契約、可追溯性與執行上下文

所有 Phase 的 JSON 產物都必須遵循共用的最小契約；Phase 間只透過版本化產物交換資料，不依賴隱性工作目錄、上一次執行結果或模型記憶。

### 所有產物的共同欄位

```json
{
  "schema_version": "1.0",
  "artifact_type": "hardware_diff_report",
  "generated_at": "2026-07-23T10:00:00Z",
  "tool_version": "git-commit-or-release-id",
  "execution_context_id": "ctx-...",
  "input_artifacts": [
    {"path": "data/output/baseline_hardware_graph.json", "sha256": "..."}
  ],
  "data": {}
}
```

- `schema_version`：供 reader 做向後相容處理；schema 不相容時必須 `blocked`，不可靜默猜測。
- `input_artifacts`：記錄上游檔案 hash，讓任何結論都可回溯到特定輸入版本。
- `tool_version`：建議為 Git commit SHA 或 release ID。
- `generated_at`：採 ISO 8601 UTC。
- 所有 list 輸出以穩定排序，JSON 使用固定序列化規則，確保 rerun 可重現。

### Execution Context（必備於 Phase 3～7）

`data/knowledge/mappings/execution_context.json` 用於固定硬體與軟體的比較範圍。缺少其中必要欄位時，Phase 3 可建立文件索引，但 Phase 4～6 不得把版本相依的建議提升為 `direct_change`。

```json
{
  "context_id": "imx93-wnc-r1-linux-imx-6.6",
  "soc": {"family": "i.MX93", "part_number": "optional", "package": "optional"},
  "baseline_board": {"id": "NXP_IMX93_EVK_SOM", "revision": "optional"},
  "custom_board": {"id": "WNC_IMX93_CUSTOM", "revision": "optional"},
  "software_baseline": {
    "kernel_branch": "linux-imx-6.6.y",
    "kernel_commit": "required-for-audit",
    "uboot_branch": "lf_v2024.04",
    "uboot_commit": "required-if-uboot-in-scope"
  },
  "build_targets": {
    "kernel_defconfig": "optional",
    "dtb": "optional",
    "uboot_defconfig": "optional"
  }
}
```

### 證據狀態與禁止自動裁決原則

- `confirmed`：CAD connectivity 與適用版本的結構化規格／原始來源直接支持。
- `likely`：有一致的 topology 與文件佐證，但尚缺 address、GPIO polarity、BOM status 等關鍵條件。
- `weak`：只有名稱、近鄰關係或非權威摘要支持；不可直接產生變更。
- 來源衝突、版本不明、DNP/RFU 狀態不明時，必須輸出 `review_required` 或 `blocked`。
- LLM 產生的摘要、分類或建議必須連回原始 evidence ID；它不是獨立權威來源。

## Phase 1 — CAD Netlist 硬體圖譜建立

### 目標

分別從 baseline 與 WNC PST netlist bundle 建立完整、正規化、可驗證的硬體圖譜（Hardware Graph）。

### 必要輸入

```text
data/raw/
├── baseline/
│   └── netlist/
│       ├── pstxnet.dat
│       ├── pstxprt.dat
│       └── pstchip.dat
└── wnc_board/
    └── netlist/
        ├── pstxnet.dat
        ├── pstxprt.dat
        └── pstchip.dat         
```

### PST 檔案責任分工

| 檔案 | 解析內容 | 用途 | 必要性 |
|---|---|---|---:|
| `pstxnet.dat` | `NET_NAME`、`NODE_NAME`、refdes、pin | 建立權威 pin-to-net connectivity | 必要 |
| `pstxprt.dat` | refdes、primitive、section、source hierarchy、root drawing | 建立元件清單及設計識別 | 必要 |
| `pstchip.dat` | primitive pin、part number、value、class、package | 補齊元件 metadata | 必要 |


### 功能

#### 1. Input Manifest 與設計識別

- 記錄 board ID、來源路徑、檔案 SHA-256、PST root drawing、export time。
- baseline / WNC 各自產生可追溯 input manifest。
- 若有 schematic PDF，才額外擷取 document number / revision，檢查其與 netlist 是否可對應。

#### 2. PST Parser

- 解析 `pstxnet.dat`：net、node、reference designator、pin number / pin label。
- 解析 `pstxprt.dat`：component、primitive、階層與 section。
- 解析 `pstchip.dat`：primitive、part number、value、class、package、pin 定義。
- 建立雙向索引：

```text
net → [component pin nodes]
component → [pins] → [nets]
primitive → [pin definitions / metadata]
```

#### 3. Netlist Normalization

- reference designator 正規化。
- net name 正規化，例如大小寫、`/`、`_`、power rail alias。
- component value、part number、package、class 的比較用 canonical form。
- 為 graph diff 建立 component pin signature 與 net neighbourhood fingerprint。

#### 4. 特殊資料規則

| 類別 | 處理規則 |
|---|---|
| `NC` / `N/C` / `NO_CONNECT` | 標記為 `no_connect_marker`；**不得建立為共享 electrical net**。 |
| `GND` | 標記為 ground net；可保留全域連接，但 diff 顯示應摘要避免節點爆量。 |
| Power rail | 依命名規則或 configuration 標記為 power net，例如 `VDD_*`、`VCC_*`、`VSYS_*`。 |
| `N123456` 類 unnamed net | connectivity 有效，但功能語意未知；應標記為 `unnamed_local_net`。 |
| DNP / DNI / DNS / NF | 屬裝配狀態或 option，不可直接判定 topology 改變；優先由 BOM 或 CAD property 確認。 |
| RFU | 保留功能但未使用的設計選項；不可直接視為 disconnected。 |
| Test point | 保留元件與連接，但 Phase 2 預設降低功能差異權重。 |
| Mounting hole | 保留 inventory；正常情況不應衍生 BSP / DTS 任務。 |

#### 5. Validation / Quality Gate

每個 board 的 netlist 建立 graph 前必須檢查：

```text
- pstxnet 中的每個 node 是否都能對應 pstxprt component。
- pstxprt component 是否都能對應 pstchip primitive；無法對應者須列出。
- 是否有 duplicate named nets、empty nets、invalid pin、unresolved refdes。
- no-connect marker 是否未被誤放入 electrical connectivity graph。
- 同一輸入是否可產生 deterministic graph JSON。
```

### 輸出

```text
data/output/baseline_input_manifest.json
data/output/baseline_hardware_graph.json
data/output/baseline_validation_report.json

data/output/wnc_board_input_manifest.json
data/output/wnc_board_hardware_graph.json
data/output/wnc_board_validation_report.json
```

### Hardware Graph 範例

```json
{
  "schema": "hardware-graph-v2",
  "board": {
    "id": "NXP_IMX93_EVK_SOM",
    "root_drawing": "SCH-55133"
  },
  "connectivity_mode": "cad_netlist_authoritative",
  "components": [
    {
      "refdes": "C46",
      "primitive": "CAP_NP_CC0402_25_DISCRETE_0.6 M",
      "part_number": "150-81480",
      "value": "1.0uF",
      "class": "DISCRETE",
      "pins": ["1", "2"],
      "sources": ["pstxprt", "pstchip"]
    }
  ],
  "nets": [
    {
      "name": "LPD4/X_VDD1",
      "normalized_name": "LPD4_X_VDD1",
      "kind": "power_net",
      "nodes": [
        {"refdes": "C46", "pin": "1"},
        {"refdes": "U2", "pin": "F1"}
      ],
      "connectivity_source": "pstxnet",
      "connectivity_confidence": 1.0
    }
  ],
  "warnings": []
}
```

---

## Phase 2 — Deterministic Hardware Graph Diff

### 目標

比較 `baseline_hardware_graph.json` 與 `wnc_board_hardware_graph.json`，辨識元件、net、pin connectivity、power rail 與功能邊界的變化。

### 比對策略

1. 先比較設計身份與 validation status；若 input 不可比較，標記 `blocked`。
2. 以 part number、primitive、pin signature、net neighbourhood 為主做 component matching。
3. reference designator 僅為其中一個匹配訊號，不可視為唯一 identity。
4. 正規化 net alias、power rail alias、DNP / RFU、test point、mounting hole 後再做 topology diff。
5. 從 node-level connectivity 產生 component-level 與 function-level 差異摘要。
6. 對所有結論保留原始 baseline / WNC node 證據。

### 元件重新編號處理

客製板常因增刪元件而改變 reference designator；例如 baseline `R45` 與 WNC `R132` 可能是同一功能元件。應使用：

```text
part number / value / primitive
+ pin count / pin signature
+ connected nets
+ neighbouring components
```

判定 `renumbering_suspected`，避免誤報為一個 removed 加一個 added。

### 差異分類

```text
added
removed
modified
renumbering_suspected
reference_only
high_confidence
review_required
blocked
normalization_details
```

### 模組組成

| 模組 | 責任 |
|---|---|
| `component_matcher.py` | 以 part number / primitive / pin signature / net neighbourhood 做 component matching 與 renumbering 判定 |
| `graph_differ.py` | node-level connectivity、net、pin 的 deterministic 差異運算 |
| `differ.py` | Phase 2 進入點，整合 matcher 與 differ 產生 `hw_diff_report.json` |
| `mapping.py` | 驗證與正規化工程師確認過的 `board_mapping.json`；僅 `confirmed` 項目具權威性並影響 diff |
| `review_classifier.py` | 對既有 diff evidence 做 deterministic 審查分級（P1–P4），輸出 `hw_diff_review.json`；不改動 connectivity 或 identity |

### 輸出

```text
data/output/hw_diff_report.json
data/output/hw_diff_review.json
```

---

## Phase 3 — Datasheet / BSP / Binding Knowledge

### 目標

建立**版本可辨識、可引用、可驗證**的知識與證據索引，將已確認或待審查的硬體差異映射為可評估的軟體需求候選。Phase 3 不得僅產生 LLM 摘要或向量 chunk；每一個後續可用的主張都必須可回到原始文件的固定位置。

```text
data/knowledge/
├── datasheets/
├── bsp_docs/
├── device_tree_bindings/
├── module_docs/
├── uboot_docs/
└── mappings/
    ├── board_mapping.json
    └── execution_context.json
```

### 文件優先序與擷取策略

| 文件類型 | 優先擷取方式 | 可產生的證據 | 注意事項 |
|---|---|---|---|
| Device Tree binding YAML | deterministic YAML/schema parse | `compatible`、required/optional property、限制條件 | 優先於文字摘要 |
| Kconfig / defconfig | deterministic parser / structure scan | symbol、dependency、default、select/imply | 必須保留來源檔與行號 |
| DTS/DTSI / U-Boot source | 留給 Phase 5 的 source resolver | 有效設定與覆寫鏈 | 不和文件索引混淆 |
| datasheet / module manual | text extraction + 有定位的摘要 | address、pin function、timing、電源條件 | 頁碼／章節為必要欄位 |
| BSP / U-Boot guide | text extraction + 人工可核對摘要 | board porting 限制、boot requirement | 須標示 BSP release |

### Knowledge Index 與 Evidence Catalog

輸出拆為兩個責任清楚的檔案：

```text
data/output/knowledge_index.json       # 文件、chunk、解析實體與適用性
 data/output/evidence_catalog.json      # 可被 System Plan/Audit 引用的原子證據
 data/output/rag_chunks.json            # 選用：僅供檢索，不能單獨作決策依據
```

> `rag_chunks.json` 可用於檢索，但不是事實資料庫。任何由它召回的文字均必須轉成附有來源定位的 `evidence_catalog` 項目，才可作為後續決策依據。

`knowledge_index.json` 的最小 document/chunk 欄位：

```json
{
  "document_id": "binding:vendor,device.yaml:linux-v6.6",
  "document_type": "device_tree_binding",
  "source_path": "data/knowledge/device_tree_bindings/vendor,device.yaml",
  "source_sha256": "...",
  "version": "linux-v6.6",
  "applicability": {
    "soc_family": ["i.MX93"],
    "kernel_version": ">=6.1,<7.0",
    "status": "candidate"
  },
  "chunks": [{
    "chunk_id": "binding:vendor,device.yaml:properties:reset-gpios",
    "locator": {"section": "properties.reset-gpios", "line_start": 85, "line_end": 103},
    "entities": {"compatible": ["vendor,device"], "properties": ["reset-gpios"]},
    "extraction_method": "deterministic_yaml_parse"
  }]
}
```

`evidence_catalog.json` 的每筆 evidence 必須包含：`evidence_id`、主張（claim）、原始 `document_id/chunk_id`、頁碼或行號（locator）、擷取方法、版本適用性、`confidence` 與 `review_notes`。不可只儲存「模型認為需要某個 DTS property」這類不可稽核內容。

### Phase 3 Quality Gate

- 每份文件都必須有 hash、類型、版本或版本未知狀態。
- binding／Kconfig 的結構化內容須優先由 parser 擷取；parser 失敗時不可偽裝成 `confirmed`。
- `compatible`、property、Kconfig symbol 的主張須有原始定位。
- 與 execution context 的 kernel/U-Boot 版本不相容或無法判定者，標示 `review_required`。
- Phase 3 不根據 net name 單獨推論 I2C address、GPIO polarity、pin function 或 regulator consumer。

---

## Phase 4 — System Plan

### 目標

以 `hw_diff_report.json`、`knowledge_index.json`、`evidence_catalog.json` 與 execution context 形成可執行但不過度推論的軟體規劃。硬體差異本身不等於需要軟體變更；System Plan 必須先判定其 software relevance，再提出受證據約束的候選行動。

### 推論鏈（不可跳階）

```text
Hardware Diff（node-level CAD evidence）
    ↓
Hardware capability / interface inference
    ↓
Software-relevant candidate 或 no_software_action
    ↓
Knowledge-backed requirement（含版本適用性）
    ↓
System Plan item（含前置條件與驗證）
```

### Software relevance 分類

| 分類 | 說明 | 典型結果 |
|---|---|---|
| `no_software_action` | 不影響可見軟體描述 | test point、mounting hole、去耦電容、已確認純被動調整 |
| `peripheral_candidate` | topology 顯示可能有周邊，但關鍵意圖未證實 | connector、未知 I2C/SPI 裝置、角色未知 GPIO |
| `configuration_candidate` | 已識別周邊／模組，尚缺部分設定 | 已知 module 但缺 IRQ polarity 或 BOM status |
| `direct_change_candidate` | hardware、適用 binding 與必要參數均有證據支持 | 可送交 source audit 的 DTS/Kconfig/U-Boot 需求 |
| `baseline_removal_candidate` | baseline-only 功能可能已移除 | 必須在 Phase 6 確認 board scope 與共用性後才可 remove |

### Actionability 規則

```text
evidence_strength: confirmed | likely | weak | connector_only | inventory_only
actionability: no_action | direct_change | review_required | blocked_until_confirmed
```

`direct_change` 至少需同時滿足：

1. topology 與元件／模組識別已確認；
2. binding、BSP 規格或原始文件適用於 execution context；
3. 必要參數已取得，例如 bus、address、IRQ、GPIO polarity、supply、clock 或 boot storage；
4. DNP/RFU／裝配狀態不構成未解決前提；
5. 結論可由 hardware evidence ID 與 knowledge evidence ID 回溯。

任何一項不滿足時，降級為 `review_required` 或 `blocked_until_confirmed`。新增被動元件、test point、僅有 connector 的差異不可自動產生 DTS、driver 或 Kconfig 變更。

### System Plan item 最小 schema

```json
{
  "plan_id": "SP-I2C3-TOUCH-001",
  "status": "review_required",
  "category": "device_tree",
  "hardware_change_ids": ["HWDIFF-0042"],
  "software_relevance": "configuration_candidate",
  "inference_basis": ["module part number identified", "I2C connectivity confirmed"],
  "proposed_change": {
    "operation": "add_node",
    "target_scope": "kernel_dts",
    "identity": {"compatible": "vendor,device", "parent_bus": "lpi2c3", "reg": "unknown"},
    "required_properties": ["reg", "interrupts", "vdd-supply"]
  },
  "preconditions": ["Confirm I2C address", "Confirm interrupt GPIO polarity", "Confirm final assembly status"],
  "evidence_ids": ["EV-HW-0042", "EV-BINDING-0091"],
  "evidence_strength": "likely",
  "actionability": "review_required",
  "acceptance_criteria": ["dtbs_check passes", "device probes", "interrupt is observed"]
}
```

### 反向變更（baseline-only）

Phase 4 可產生 `baseline_removal_candidate`，但不能直接結論為 source remove。它必須保留 baseline 與 WNC 的硬體證據、BOM/assembly 狀態、預期 DTS/U-Boot 範圍及「是否可能為共用 source」的未決事項，交由 Phase 6 做 target-aware 判定。

輸出：

```text
data/output/system_plan.json
```

---

## Phase 5 — Source Code Inventory 與 Source Resolution

### 目標

掃描 Linux kernel、NXP BSP、U-Boot、DTS/DTSI/overlay、Kconfig、defconfig、driver 與 board-specific patch，並建立「檔案中出現什麼」與「在指定 board target 下實際生效什麼」兩種不同層次的資料。不得以單純 grep 結果作為最終 audit 依據。稽核對象只有 **WNC 客製板的 target source**；baseline board 的 BSP source 為選用的 reference-only 參考層（見下）。

### 輸出

```text
data/output/source_code_inventory.json
 data/output/source_resolution_graph.json
```

### `source_code_inventory.json`：宣告層

記錄原始 source entity 及位置：

- DTS/DTSI/overlay 的 node、label、`compatible`、`reg`、GPIO、interrupt、clock、regulator、pinctrl；
- DTS `#include`、phandle 與 property 定義位置；
- Kconfig symbol、dependency、`select`／`imply`、defconfig／fragment 指定；
- U-Boot board config、defconfig、Kconfig、SPL、DTS、Makefile 關係；
- driver 的 compatible match table 與 board-specific patch；
- 每個 source root 的 Git commit、dirty state 與掃描時間。

### `source_resolution_graph.json`：有效設定層

對 execution context 指定的 board target 解析：

```text
board target
  → kernel/U-Boot defconfig
  → Kconfig dependency closure
  → top-level DTS
  → DTSI include chain / overlay
  → node property override chain
  → effective node status / phandle / pinctrl / regulator
  → driver binding candidate
```

DTS audit 必須以**有效設定**為準，而非只看某一檔案中是否出現 node。例如應能辨識：node 在 `.dtsi` 定義，但在 board `.dts` 被 `status = "disabled"`；或 property 在上層被覆寫。

對 device node 的主要比對 identity 不可只有 `compatible`；建議至少採用：

```text
compatible + parent bus/path + reg
```

必要時加上 IRQ、supply phandle、pinctrl group、alias 或 label。Kconfig 也必須保留 dependency 是否滿足及最後有效值，而非僅回報字串出現。

### 選用：Baseline Source 作為參考層（reference-only）

Phase 5 的**稽核對象只有 WNC 客製板的 target source**（`--linux-root` / `--uboot-root`）。可另外選擇性提供 baseline board 的 BSP source（`--baseline-linux-root` / `--baseline-uboot-root`），作為**參考層而非稽核對象**，用途：

- **已知可運作的移植樣板**：baseline 若對共用周邊已有可開機的 DTS node / driver 設定，可作為 Phase 6 `add_items` 的具體移植依據（附 baseline file/line 證據），而非只憑 binding 文件推測 `expected`。
- **反向變更（`baseline_removal_candidate`）的 ground truth**：判定 baseline-only 功能是寫在專屬 `.dts` 還是共用 `.dtsi`、overlay/SKU option 或 runtime-detect，並做 consumer 分析——這是 Phase 6 `remove_items` 高門檻結論的必要輸入。缺少 baseline source 時，這類項目只能降級為 `review_required`。
- **source-level 一致性稽核**：兩板共用同一 kernel branch 時，比對 baseline 與 WNC 的 effective config，交叉驗證 Phase 2 的硬體差異（例如辨識「HW 變了但 source 未對應修改」或反之）。

不變式（invariant）：

- baseline source 一律標記 `role: reference`，WNC source 為 `role: audit_target`；Phase 6 只對 `audit_target` 做 `matched`/`add`/`modify`/`remove` 判定。
- baseline source 是 evidence，**不是獨立權威**，其結論仍須連回原始 evidence ID（與「證據狀態與禁止自動裁決原則」一致）。
- 若 baseline 與 WNC 的 kernel 版本不可比較，或未提供 baseline BSP，Phase 5 仍以 WNC target 正常運作，baseline 參考自動略過。

### Phase 5 Quality Gate

- 所有 source 結論有 file path、line range、commit hash 與 target scope。
- 未能展開 include／overlay 的 DTS 結論標示 `incomplete_resolution`，不可用來判定 `matched`。
- 未指定 board target、defconfig、DTB 或 source commit 時，Phase 6 僅能產生 `review_required`。
- Kernel 與 U-Boot inventory 必須分開記錄與比較，不共用模糊的 `source_file` 結論。

---

## Phase 6 — Source Code Audit

### 目標

以 System Plan 對照指定 board target 的 source resolution，產生可交付給 BSP／bring-up 工程師的結果與可驗證工作項目。第一步不是分類 add/modify/remove，而是確認比較範圍、版本與計畫前提是否成立。

### Audit 判定順序

```text
1. execution context / source commit / board target 是否完整？
2. hardware evidence 與知識 evidence 是否足夠？
3. System Plan 的 preconditions 是否已滿足？
4. DTS/Kconfig/U-Boot entity 是否在有效設定中被正確解析？
5. expected 與 observed 是否以 semantic identity 比對？
6. 才輸出 matched / add / modify / remove / review_required / blocked。
```

### 最終分類

| 分類 | 說明 |
|---|---|
| `matched_items` | 指定 target 的有效 source 設定符合 System Plan，且證據與版本完整 |
| `add_items` | 已確認需求存在，而有效 source 中沒有對應實體 |
| `modify_items` | 找到相同 semantic entity，但 property、status、dependency 或設定不符 |
| `remove_items` | 僅限 custom-board 專屬內容，且 baseline-only capability、assembly 狀態與無其他消費者均已確認 |
| `review_required_items` | evidence、scope、BOM、address、GPIO polarity、版本或解析結果不足 |
| `blocked_items` | 缺少必要輸入、schema/version 不相容或無法解析比較目標 |

> `remove_items` 是高門檻結論。若 source 是共用 `.dtsi`、overlay/SKU option、runtime-detect 功能，或尚未證實 custom board 最終裝配狀態，必須歸為 `review_required_items`，不可自動要求刪除 driver 或 DTS node。

### Audit item 最小 schema

```json
{
  "audit_id": "AUD-USB1-003",
  "plan_id": "SP-USB1-001",
  "result": "modify",
  "comparison_scope": {
    "board_target": "imx93_wnc_defconfig",
    "kernel_commit": "...",
    "uboot_commit": "optional"
  },
  "expected": {
    "entity_type": "dts_node",
    "identity": {"compatible": "vendor,device", "parent_bus": "lpi2c3", "reg": "0x38"},
    "properties": {"status": "okay", "interrupts": "required", "vdd-supply": "required"}
  },
  "observed": {
    "source_file": "arch/arm64/boot/dts/freescale/imx93-wnc.dts",
    "line_range": [150, 173],
    "effective_properties": {"status": "okay", "interrupts": null, "vdd-supply": "&reg_3v3"}
  },
  "match_basis": ["compatible", "parent_bus", "reg"],
  "evidence_ids": ["EV-HW-0042", "EV-BINDING-0091"],
  "confidence": "confirmed",
  "verification": ["make dtbs_check", "boot probe log", "interrupt counter validation"]
}
```

### Software Task 最小內容

每個 task 應包含：`task_id`、priority、risk、source targets、hardware/knowledge evidence IDs、preconditions、具體 implementation steps、verification steps、rollback 與 status。驗證至少涵蓋適用的 `dtbs_check`、建置、boot log、bus communication、IRQ／wakeup 或 power sequence 檢查。

輸出：

```text
data/output/source_code_audit_report.json
data/output/software_tasks.json
```


## Phase 7 — Engineering Report 與 Jira

### 目標

將 Phase 2～6 的所有產物彙整成單一、可追溯的工程報告,提供人類可讀(Markdown)與機器可讀(JSON)兩種格式,並可選擇性地把 software task 匯出 / 推送到 Jira。Phase 7 **只做彙整與呈現,不重新推導任何結論**:所有數字與判定都來自各階段既有的 deterministic summary,並以 id 串接(`hardware_change → plan_id → audit_id → task_id`)。LLM 若啟用,僅重寫執行摘要的敘述文字,不得新增任何數字、裝置或結論(設計原則 #2)。

### 行為

- **一定會產出報告。** 任一上游 artifact 缺席或 blocked 時,對應段落標記 `available: false` 並附原因,整體 `readiness` 如實反映,不會 crash(沿用全 pipeline 的 graceful-degrade 慣例)。
- **`readiness`** 三態:`actionable`(有已確認的 add/modify/remove/matched)、`review_required`(可比對但每項都需人工確認)、`blocked_upstream`(缺 build artifact / execution context,無法稽核)。
- **Blockers** 彙整 audit 的 `blocked_reasons` + task preconditions + 硬體 comparability,去重後列出「目前卡在哪裡」。
- **Traceability** 取樣 `hardware_change → plan → audit → task` 完整鏈(含總數)。

### 模組組成

| 檔案 | 功能 |
| --- | --- |
| `schemas.py` | envelope + `engineering_report` 契約常數 |
| `report_writer.py` | `ReportWriter`:彙整全 pipeline → `engineering_report.json` + `.md` |
| `markdown.py` | 人類可讀報告渲染(readiness banner、優先序 task 表、追溯表) |
| `jira_client.py` | `JiraClient`:software_task → Jira issue;預設 dry-run 匯出,`--push` 才實際建立 |
| `llm_narrative.py` | `NarrativeAssistant`:選用 Orion,僅重寫執行摘要文字(advisory) |

### Jira 匯出 / 推送

- 預設只寫 **dry-run** `jira_export.json`(即「將會建立的 issue」),不需網路。
- 每個 task 對映一個 issue:`summary`、`description`(含 traceability、implementation/verification steps、rollback、evidence)、`labels`(`result-*`/`priority-*`/`risk-*`/`status-*`)、`priority`(P1–P4 → High/Medium/Low/Lowest)。
- `review_required` 一律標成 `status-needs_info` 的「調查」issue,不是已核准的變更(設計原則 #4)。
- 只有在同時具備 `--push` + `--jira-project` + `.env` 憑證(`JIRA_BASE_URL` / `JIRA_USER_EMAIL` / `JIRA_API_TOKEN`)時才會實際 POST;否則優雅降級為 dry-run 並記錄 warning。

輸出:

```text
data/output/engineering_report.json
data/output/engineering_report.md
data/output/jira_export.json        # 執行 --jira / --push 時
```


# 目錄結構

```text
imx93_hw_analyzer/
├── config.py
├── README.md
├── requirements.txt
├── data/
│   ├── raw/
│   │   ├── baseline/
│   │   │   ├── netlist/
│   │   │   │   ├── pstxnet.dat
│   │   │   │   ├── pstxprt.dat
│   │   │   │   └── pstchip.dat
│   │   │   └── MIMX93-EVKB.pdf              # optional
│   │   └── wnc_board/
│   │       ├── netlist/
│   │       │   ├── pstxnet.dat
│   │       │   ├── pstxprt.dat
│   │       │   └── pstchip.dat
│   │       └── MIMX93-WNC-EVKB.pdf              # optional
│   ├── knowledge/
│   │   ├── mappings/
│   │   │   └──board_mapping.json
│   │   └──
│   └── output/
├── src/
│   ├── phase1_netlist/
│   │   ├── input_manifest.py
│   │   ├── pst_parser.py
│   │   ├── netlist_normalizer.py
│   │   ├── netlist_validator.py
│   │   └── graph_builder.py
│   ├── phase2_diff/
│   │   ├── component_matcher.py
│   │   ├── graph_differ.py
│   │   ├── differ.py
│   │   ├── mapping.py                    # 驗證工程師確認過的 board_mapping.json
│   │   └── review_classifier.py          # 產生 P1–P4 diff 審查優先序佇列
│   ├── phase3_knowledge/
│   ├── phase4_system_plan/
│   ├── phase5_source_scan/               # declaration(dts/kconfig/uboot) + effective(dtb/.config) 掃描
│   ├── phase6_code_audit/
│   ├── phase7_report/                    # engineering report(json + md)+ Jira export
│   │   ├── schemas.py
│   │   ├── report_writer.py
│   │   ├── markdown.py
│   │   ├── jira_client.py
│   │   └── llm_narrative.py              # 選用 LLM，僅重寫敘述文字
│   └── optional_pdf_evidence/            # 規劃中，尚未接入預設 pipeline
│       ├── extractor.py
│       ├── pdf_router.py
│       └── vision.py
├── run_netlist_ingest.py                         
├── run_diff.py
├── run_diff_review.py
├── run_knowledge.py
├── run_pdf_evidence.py                   # 規劃中，尚未實作（目前 PDF/Vision 程式碼在 main.py）
├── run_system_plan.py
├── run_source_scan.py
├── run_code_audit.py
├── run_report.py
└── run_pipeline.py                       # 編排 Phase 2～7 的一鍵執行
```

---

# 執行方式

## Step 1：預設 Netlist-only 硬體圖譜建立

```bash
python run_netlist_ingest.py  --netlist-dir data/raw/baseline/netlist  --board-id NXP_IMX93_EVK_SOM  --output-name baseline 

python run_netlist_ingest.py  --netlist-dir data/raw/wnc_board/netlist  --board-id WNC_IMX93_CUSTOM  --output-name wnc_board
```

## Step 2：硬體圖譜差異比對

```bash
python run_diff.py --baseline data/output/baseline_hardware_graph.json --custom data/output/wnc_board_hardware_graph.json --baseline-validation data/output/baseline_validation_report.json --custom-validation data/output/wnc_board_validation_report.json --mapping data/knowledge/mappings/board_mapping.json --output data/output/hw_diff_report.json --review-output data/output/hw_diff_review.json

python run_diff_review.py --diff data/output/hw_diff_report.json --output data/output/hw_diff_review.json
```

## Step 3：建立知識索引

```bash
python run_knowledge.py  --knowledge-dir data/knowledge  --output-dir data/output 
```

## Step 4：產生 System Plan

```bash
python run_system_plan.py --mode baseline-diff --diff data/output/hw_diff_report.json --knowledge data/output/knowledge_index.json --output data/output/system_plan.json
```

## Step 5：掃描 source code

```bash
python run_source_scan.py \
  --linux-root /path/to/wnc-linux-bsp \
  --uboot-root /path/to/wnc-u-boot \
  --board-name wnc_board \
  --baseline-linux-root /path/to/baseline-linux-bsp \   # 選用：reference-only 移植樣板 / 移除判定 ground truth
  --output data/output/source_code_inventory.json
```

## Step 6：執行 source code audit

```bash
python run_code_audit.py \
  --system-plan data/output/system_plan.json \
  --source-inventory data/output/source_code_inventory.json \
  --audit-output data/output/source_code_audit_report.json \
  --tasks-output data/output/software_tasks.json
```

## Step 7：產生工程報告(選用 Jira 匯出)

```bash
# 彙整全 pipeline → engineering_report.json + engineering_report.md
python run_report.py

# 選用：同時產生 Jira dry-run 匯出（jira_export.json，不需網路、不會建立 issue）
python run_report.py --jira --jira-project IMX93

# 選用：以 LLM 重寫執行摘要文字（需 ORION_API_KEY）
python run_report.py --llm

# 選用：實際推送到 Jira（需 .env 憑證 + --jira-project；會建立真實 issue）
python run_report.py --jira --jira-project IMX93 --push
```

## 一鍵執行(Phase 2～7)

```bash
# 預設鏈：knowledge → system_plan → code_audit → report（全離線可跑）
python run_pipeline.py

# 完整鏈（含 Phase 5;需已 build 的 source tree）
python run_pipeline.py --with-diff --with-source-scan \
  --linux-root /path/to/wnc-linux-bsp --uboot-root /path/to/wnc-u-boot \
  --llm
```


---

# Phase 1 MVP 開發順序

## Sprint 1：PST Parser

1. 解析 `pstxnet.dat` 的 `NET_NAME` 與 `NODE_NAME`。
2. 解析 `pstxprt.dat` 的 component / primitive / hierarchy。
3. 解析 `pstchip.dat` 的 component metadata 與 pin 定義。
4. 產出 canonical `hardware_graph.json`。

## Sprint 2：Normalization 與 Validation

1. net alias、power net、unnamed net 正規化。
2. `NC`、DNP、RFU、test point、mounting hole 分類。
3. node / component / primitive consistency validation。
4. deterministic output 與 regression fixture。

## Sprint 3：Graph Diff

1. component matching 與 renumbering detection。
2. net / pin connectivity diff。
3. 產生 node-level evidence、confidence 與 review queue。
4. 只將 high-confidence、可解釋的差異傳遞至 Phase 3 / 4。

---

# 設計原則與限制

## 設計原則

1. **Connectivity 由 CAD netlist 決定。** PDF、OCR、Vision 與 LLM 不得覆寫。
2. **LLM 不直接決定最終實作。** 它只協助文件理解、功能分類、軟體需求草案與報告表達。
3. **所有結果可重現且可追溯。** Diff 和 software task 必須能回溯到原始 netlist、node、datasheet/binding 與 source file。
4. **資料來源衝突不自動裁決。** 輸出 `review_required` 或 `blocked`。
5. **元件編號不是唯一 identity。** 須以元件特徵與 topology context 處理 renumbering。

## 目前限制

- Netlist 描述電氣連接，不一定包含完整的設計意圖、電源時序、阻抗約束、物理位置或 assembly status。
- DNP / DNI / RFU 的最終裝配狀態仍可能需要 BOM、AVL 或原生 CAD property。
- DDR、PMIC power sequence、Wi-Fi power-on sequence、Type-C role switch 等仍需結合 datasheet 與 bring-up 經驗。
- 即使 netlist 顯示 pin 相連，也不能僅憑 net name 自動推導完整 DTS 或 driver 行為。
- baseline 與 WNC 的 SoC、主要版本或設計目的若不可比較，必須先標示 `blocked` 或 `review_required`。
 

---

# 結論

本系統的預設路徑是以 baseline 與 WNC 的 CAD-native PST netlist 建立可靠的電氣拓撲，並用 deterministic graph diff 識別硬體變更。PDF 與 Vision LLM 不再是 Phase 1 的必要條件，也不負責連線辨識；僅在高風險或語意不明的 review 情境，提供補充證據。

```text
Baseline netlist + WNC netlist
    ↓
Deterministic Hardware Graph / Diff
    ↓
Datasheet / Binding-backed System Plan
    ↓
Reproducible Source Code Audit
    ↓
Add / Modify / Remove / Review / Blocked 建議
```
# 簡報製作提示詞（Presentation Generation Prompts）

> 本檔案只包含「提示詞」**規則：投影片上呈現的文字一律英文；講稿（speaker notes）一律繁體中文。**
>
> **本版針對「7 分鐘報告時間」設計**：分成「主線 10 頁」（現場實際講，總長抓 ~6.85 分鐘，
> 留緩衝）+「備用／隱藏 9 頁」（詳細技術內容，平常收起來，只有被問到細節或有多的時間才翻出來）。
>
> ⚠ **本版所有數字都是 2026-08-07 那次 run 的實測值，而且是「工程師尚未進行任何人工決策」
> 的狀態**（decision ledger 為 0 筆，所以 13 個裝置全部停在「待人工確認」、0 個 auto_task）。
> 這不是缺點，是設計要的結果，簡報裡要主動講清楚：**光靠證據齊全，閘門不會自動把任何東西
> 升級成任務，一定要有人簽名。** 若報告前你先在決策頁確認了幾個裝置並重跑，
> 記得回頭更新 Slide 4 卡片 3 與其講稿。



---

## 時間分配總覽（主線，目標 7 分鐘，抓 ~6.85 分鐘留緩衝）

| # | 投影片 | 講稿抓時 | 累計 |
|---|---|---:|---:|
| 1 | 首頁 | 15 秒 | 0:15 |
| 2 | 專案動機 | 40 秒 | 0:55 |
| 3 | 系統架構總覽（Phase 1–7，濃縮版） | 75 秒 | 2:10 |
| 4 | 執行成果 | 40 秒 | 2:50 |
| 5 | **AI 審查助手（本專案主打）** | 60 秒 | 3:50 |
| 6 | 對 WNC 的貢獻 | 40 秒 | 4:30 |
| 7 | 瓶頸與解法（濃縮版，兩點合併） | 55 秒 | 5:25 |
| 8 | 未來方向 | 40 秒 | 6:05 |
| 9 | Key Takeaways | 35 秒 | 6:40 |
| 10 | Q&A（開場白） | 10 秒 | 6:50 |


> 備用／隱藏頁（9 頁，見文末「備用頁」章節）不算在上面的時間內：平時簡報放在主線頁「之後」
> 且標記隱藏／備用，只有被問到細節，或報告時間比預期寬鬆，才切換出來講。

---

## 全域風格指南（餵給簡報生成工具的共用前綴）

```
Create a professional, engineering-oriented slide deck for an internal WNC project
review presentation. Style: clean, modern tech/semiconductor aesthetic, dark or
deep-navy background with light text, accent color electric blue or teal, monospace
font for code/file-path snippets, sans-serif for body text. Aspect ratio 16:9.
Diagrams should look like pipeline/flow diagrams (boxes + arrows) or layered
architecture diagrams, not clip art. All on-slide text must be in English. Keep
each slide uncluttered — use columns, cards, numbered steps, or small tables
rather than paragraphs of prose. Consistent header style across all slides
(top-left small label + large slide title). Slides marked "[BACKUP SLIDE]" in
their notes should get a small "BACKUP" ribbon/tag in a corner so the presenter
can visually tell them apart from the main flow while clicking through.
```

---

# 主線頁（現場實際報告，共 10 頁）

## Slide 1 — Title Page（首頁）　`15s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Title slide.
Layout: centered, large title, subtitle below, presenter info block at the bottom.

Title: "Hardware-Software Co-Design Analyzer"
Subtitle: "Automated Baseline-to-Custom-Board Diff & BSP Porting Assistant"

Bottom info block (three lines, small caps or label style):
  Project: Hardware-Software Co-Design Analyzer (BSP Porting Automation)
  Department: TR2320
  Presenter: Kai-Hao Yang

Optional footer: date "August 2026". Keep the slide minimal — no bullet points here.
```

### 講稿（繁體中文，~15 秒）

> 各位好，我是凱皓，來自TR2320。今天要報告的專案是「硬體軟體協同設計分析器」，
> 目標是把公版與 WNC 客製板的硬體差異，自動轉成可追溯的 BSP porting 建議。

---

## Slide 2 — 專案動機（Why this project exists）　`40s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Problem-statement slide, compact (this is a 7-minute talk — keep it
to ONE sentence per bullet).
Layout: left column "THE PROBLEM" (3 short bullets), right column "THE GOAL"
(3 short bullets), no sub-bullets, no paragraphs.

Header: "Why this project exists"

Left — THE PROBLEM:
  - Every custom board starts as a modified copy of an NXP baseline board;
    engineers must manually diff two large schematic PDFs, page by page, to
    find what changed
  - Manual visual diffing is slow, inconsistent, and error-prone — a missed
    change can surface only later, at hardware bring-up
  - Reference designators are NOT stable identity across board revisions
    (e.g. baseline SoC "U1" == WNC board SoC "U600") -- naive diffing misreads
    this as a removed + added component

Right — THE GOAL:
  - A deterministic, CAD-netlist-driven pipeline that surfaces exactly what
    hardware changed, in engineering terms
  - Turn CONFIRMED hardware changes into traceable, evidence-backed software
    change candidates -- never a free-form AI guess
  - Long-term: go from "recommend the change" to "apply it and verify the
    build" -- automated BSP porting
```

### 講稿（繁體中文，~40 秒）

> WNC 每一片客製板，本質上都是從公版修改而來，過去工程師要靠人工一頁一頁比對兩份電路圖
> （原理圖 PDF），找出硬體到底改了什麼——這個過程很慢、容易漏看，而且元件編號在不同板子
> 版本間並不穩定，像公版的 SoC 編號 U1，到 WNC 板變成 U600，其實是同一顆晶片，單純比對
> 編號會誤判成「刪除又新增」。這個專案的目標，
> 是做一套以 CAD netlist 為準的 deterministic 分析管線，把「已確認」的硬體差異轉成有證據
> 依據的軟體修改建議，長期目標則是從「產生建議」進一步做到「自動套用、驗證建置成功」，
> 也就是自動化 BSP porting。

---

## Slide 3 — 系統架構總覽（Phase 1–7，濃縮版）　`75s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Full-pipeline architecture overview (condensed — this is the ONLY
architecture slide in the main flow; full per-phase detail lives on backup
slides, referenced with a small footer note).
Layout: one horizontal pipeline diagram of 7 connected stage boxes (left to
right, arrows between them), each box with a phase number, short name, and a
4-6 word caption. Two "invariant" strips below.

Header: "System architecture: 7-phase deterministic pipeline"

Pipeline boxes (left to right):
  [Phase 1] Hardware Graph      -- "Parse CAD netlists into a verified graph"
  [Phase 2] Deterministic Diff  -- "Refdes demoted to one weighted signal
                                    among part ID + topology"
  [Phase 3] Knowledge Index     -- "Datasheet / binding / Kconfig evidence"
  [Phase 4] System Plan         -- "Hardware change -> software candidate;
                                    AI drafts a CITED answer per design check"
  [Phase 5] Source Scan         -- "Kernel/U-Boot inventory + resolution"
  [Phase 6] Code Audit          -- "Plan vs. actual source -> gap classification"
  [Phase 7] Engineering Report  -- "Report + traceability + task/patch/handoff
                                    export (AI rewrites summary prose only)"

Bottom strip 1: "Hardware connectivity is authoritative from the CAD netlist
ONLY -- never inferred, never guessed."
Bottom strip 2: "LLM is advisory-only, but never unaided: it is fed schematic
pages, BOM rows, knowledge-base excerpts and real source before it answers, and
must cite what it used. It drafts and cites -- the deterministic gate decides."

Small footer note (italics, small font): "Backup slides available for a
phase-by-phase deep dive, the AI grounding pipeline, and the trust safeguards."
```

### 講稿（繁體中文，~75 秒）

> 這是整體架構，總共 7 個階段，單向資料流，後面階段只讀前面的結果，不會回頭重新推導。
> 最前面輸入是公版跟 WNC 板各自的 CAD netlist。Phase 1 把它解析成一份正規化的硬體圖譜；
> Phase 2 拿兩份圖譜做 deterministic 比對——先套用一份工程師已確認過的元件對應表（像
> U1 對 U600），沒有對應到的部分再用料號、pin 特徵、net 拓樸相似度去自動評分配對，
> 分數不夠明確就不猜、直接丟進待審查清單，這就是剛剛重新編號問題的解法；Phase 3 平行
> 建立 datasheet、binding、Kconfig 的證據索引；Phase 4 把「已確認的硬體差異」加上
> 「知識證據」，用一條不能跳步驟的推理鏈推導出軟體修改候選項目，同時替每一項還沒確認的
> 設計檢查產生一則「有出處引用」的 AI 預答——這是下一頁的重點，等一下展開講；
> Phase 5 掃描實際的 kernel、U-Boot 原始碼，區分「寫了什麼」跟「board target 下實際生效
> 什麼」；Phase 6 把候選項目拿去跟實際原始碼比對，判斷要新增、修改還是已經符合；最後
> Phase 7 把全部彙整成工程報告、Jira 任務、patch 草稿，還有一份給下一個工具用的交接檔。
> 整條管線有兩條鐵律貫穿始終：硬體連線關係永遠只從 CAD netlist 來；LLM 全程是輔助角色，
> 但不是讓它空手作答——系統會先把原理圖、BOM、知識庫、真實原始碼餵給它，並要求它標明
> 引用來源，最後拍板「能不能動工」的仍然是固定條件式邏輯，不是 AI。
> 每個階段的詳細技術內容我準備了備用投影片，有時間或有興趣我可以再展開。

---

## Slide 4 — 執行成果（Execution Results）　`40s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Metrics/results slide.
Layout: 4 large stat cards across the top, plus 1 short bullet line below.

Header: "Execution results (measured — run of 2026-08-07)"
Sub-header (small, italic, important for honesty): "This is the state the
pipeline hands to the engineer BEFORE any human sign-off — nothing below has
been filtered by a human decision yet."

Stat card 1: "Raw net changes -> device issues" | "345 -> 13" | "345 net-level
  review items collapsed into 13 IC/board-level issues; the deterministic P1-P4
  classifier ranks them 38 / 21 / 7 / 279 -- 81% land in P4 (lowest priority,
  no software impact)"
Stat card 2: "Evidence-complete devices" | "10 / 10" | "every one of the 10
  IC-level devices has all six mandatory evidence fields auto-resolved (MPN,
  function before/after, SoC pin & pinmux, bus topology, Linux binding/driver,
  DTS-vs-PCB rationale)"
Stat card 3: "Decision routing" | "13 pending sign-off" | "3-state router is
  live; with zero human decisions recorded so far, all 13 correctly sit in
  'needs_confirmation' -- the gate refuses to promote anything to a task on
  evidence alone"
Stat card 4: "Grounded AI review drafts" | "22 / 24 checks cited" | "every open
  design check already has a pre-drafted answer citing a schematic page, BOM
  row, KB excerpt or source file:line -- see next slide"

Bottom line: "The human sign-off loop is wired end to end: the moment an
engineer confirms a device in the review UI, the next run promotes it to an
actionable task automatically. Nothing has been confirmed yet -- by design,
that decision is the engineer's, and this deck reports the pre-decision state."
```

### 講稿（繁體中文，~40 秒）

> 先講清楚一件事：**這頁呈現的是管線交到工程師手上、但還沒有任何人工決策之前的狀態。**
> 硬體差異原始有 345 筆 net 層級的待審項目，透過 deterministic 的分級收斂成 13 個
> 裝置層級議題；分級結果是 P1 38 筆、P2 21 筆、P3 7 筆、P4 279 筆——八成以上落在最低優先、
> 判定無軟體影響。第二格，10 顆 IC 級裝置的六大強制證據欄位全部自動補齊。
> 第三格，三態決策路由已經上線，因為目前還沒有任何人按下確認，所以 13 個裝置全部正確地
> 停在「待人工確認」——這正是設計要的：**光靠證據齊全，閘門不會自己把任何東西升級成任務，
> 一定要有人簽。** 最後一格是這次最大的進展：那 24 項設計檢查裡有 22 項，AI 已經預先寫好
> 答案而且標明了引用來源——下一頁展開講。

---

## Slide 5 — AI 審查助手（AI Review Assistant）　`60s`


### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Feature spotlight + screenshot slide (this is the flagship slide of
the deck -- give it visual weight).
Layout: left half = a 5-input "grounding fan-in" diagram, the five source boxes
converging with arrows into a single "AI draft" box, then one arrow out to a
"cited answer" card; right half = one large screenshot frame with a caption.

Header: "AI review assistant: a drafted answer with a citation, not a guess"

Left — WHAT THE AI ACTUALLY READS BEFORE IT ANSWERS (5 fan-in boxes):
  - "Schematic pages" -- the relevant page is rasterised and vision-read:
    net routing, pull/resistor values, polarity marks, I/O voltage labels
  - "BOM rows" -- real MPN, DNP / assembly state, footprint, vendor
  - "Knowledge base" -- BSP docs, DT bindings, Kconfig the engineer uploaded
  - "Datasheet / Reference Manual" -- keyword-scored page excerpts
  - "Live source" -- kernel / U-Boot / dt-bindings (Phase-5 scan first, remote
    grep only as fallback)
  --> "One drafted answer per open design check, each with a grounded_in citation"

Small measured strip under the diagram (monospace, small):
  "Measured, run of 2026-08-07 -- 13 devices / 24 design checks:
   22 of 24 answers carry an explicit source citation.
   Grounding hit rate: schematic 13/13 · BOM 10/13 · knowledge base 8/13 ·
   datasheet 7/13 · source code 7/13
   Full batch actually executed: 15 calls, $2.38, 12.2 min -- not an estimate."

Right frame caption: "Decision review page -- the AI's raw grounding expanded:
  the actual schematic page and the actual .dts lines its answer cites"
Right frame placeholder: [SCREENSHOT PLACEHOLDER 1]

Bottom strip (full width): "The engineer no longer opens three PDFs and an SSH
session per check -- the evidence is already on screen, and every claim is
auditable in one click."
```

### 講稿（繁體中文，~60 秒）

> 這頁是整個專案最主要的差異點。一般講「用 AI 輔助審查」，通常是把問題丟給模型讓它自由
> 發揮；這裡不是。系統會先自己去把證據找齊：把對應的原理圖頁面轉成圖片、讓模型真的去看圖，
> 讀 net 怎麼走、電阻值、極性標記、I/O 電壓標註；查 BOM 拿到真實料號跟有沒有免裝；
> 搜工程師已經上傳到知識庫的 BSP 文件、device-tree binding 跟 Kconfig；找 datasheet 對應
> 頁面；最後還會直接讀遠端 kernel 跟 u-boot 的原始碼——優先用 Phase 5 已經掃好的結果，
> 掃不到才即時連遠端 grep。這五種依據全部餵進去之後，模型才對每一項設計檢查產生預答，
> 而且被要求標明「這句話是根據哪一頁、哪一個檔案第幾行」。
> 實測這次 13 個裝置、24 項設計檢查，其中 22 項帶著明確出處；原理圖依據 13 個裝置全中，
> BOM 10 個、知識庫 8 個、datasheet 跟原始碼各 7 個。而且這不是抽樣估算——整批 15 次呼叫
> 真的跑完了，總共花 2.38 美元、12.2 分鐘。
> 右邊這張截圖就是工程師實際看到的畫面：他可以把 AI 引用的原理圖頁面跟 dts 片段直接展開
> 核對，不必自己去翻三份 PDF 再開一個 SSH。這才是真正省下來的時間。

---

## Slide 6 — 對 WNC 的貢獻（Contribution to WNC）　`40s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Value/impact slide.
Layout: 4 icon + short-headline + one-line-detail cards in a 2x2 grid.

Header: "Contribution to WNC"

Card 1 — "~96% fewer things to open": "345 net-level review items collapse into
  13 device-level issues a human actually reviews -- every conclusion still
  traceable back to a netlist / datasheet / source-code ID"
Card 2 — "Reusable matching method": "Reference designator is demoted from
  'identity' to one weighted signal among part number, pin signature and net
  topology -- and a match must still clearly beat the runner-up. Reusable for
  every future board revision"
Card 3 — "Build-automation groundwork": "Isolated git worktree per device +
  remote bitbake check already runs end to end today"
Card 4 — "Self-improving evidence loop": "When the AI can't ground an answer it
  names the missing document; one click fetches the DT binding from the remote
  tree or queues it for upload -- re-index, and the next run answers it"
```

### 講稿（繁體中文，~40 秒）

> 對 WNC 最直接的貢獻：第一，工程師真正要打開來看的東西，從 345 筆 net 層級項目收斂成
> 13 個裝置層級議題，大約少了九成六，而且每個結論都可以回溯
> 到原始證據；第二，元件比對方法可以直接沿用到未來其他板子；第三，build automation 的
> 骨架已經做出來、每個裝置各自開一個獨立的 git worktree，可以端到端執行；第四，
> 這個工具會愈用愈準——當 AI 找不到依據，它會直接說「缺哪一份文件」，工程師按一下就能從
> 遠端原始碼樹把對應的 binding 抓回知識庫，或標記成待上傳；重建索引之後，下次同樣的問題
> 它就答得出來了。這是一個會自己補強證據的閉環，不是一次性的腳本。

---

## Slide 7 — 瓶頸與解法（Bottlenecks & Solutions，濃縮版）　`55s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Two-item problem -> solution slide (condensed — full detail for
each item lives on its own backup slide, referenced via a small footer note).
Layout: 2 cards side by side, each with a "BOTTLENECK" line and a "SOLUTION"
line.

Header: "Bottlenecks and how they were solved"

Card 1 — "Component renumbering":
  Bottleneck: "Same physical part, different reference designator between
    baseline and WNC board (e.g. baseline SoC 'U1' == WNC board SoC 'U600')
    -- naive diff misreads this as remove+add"
  Solution: "A confirmed part-mapping list handles known cases instantly;
    everything else is auto-scored by part number + pin signature + net
    topology, and anything not clearly resolved is routed to human review
    instead of being guessed"

Card 2 — "Patch drafts not yet precise enough to auto-apply" (current, open):
  Bottleneck: "Build-automation's apply-patch step currently skips for most
    tasks -- it needs a precise file+line anchor, which today's per-device
    evidence often can't yet provide"
  Solution (in progress): "Improve source-anchor resolution in Phase 5/6 so
    every patch draft carries a verifiable citation before auto-apply"

Footer note (small, italics): "3 backup slides available: full root-cause
chain for each bottleneck above, plus why an early Vision-model approach was
replaced by CAD-netlist-based matching."
```

### 講稿（繁體中文，~55 秒）

> 這裡講兩個實際踩過的坑。第一個：公版跟 WNC 板常常是同一顆元件、不同編號，連 SoC 本身
> 都是如此——公版的 U1 到 WNC 板變成 U600，naive 的比對方式會誤判成刪除加新增；
> 解法分兩層：已經確認過的元件對應，直接套用工程師確認過的對應表，不用每次重新猜；
> 沒對應到的部分，才用料號、pin 特徵、net 拓樸相似度去自動評分配對，只要分數不夠明確
> 贏過第二名，就不猜、直接丟進人工覆核清單。第二個是目前還沒解決、卡住的部分：
> build automation 嘗試把 patch 自動套用到原始碼、跑一次建置驗證，這個流程已經可以跑，
> 但套用 patch 這一步，因為需要精準指到「哪個檔案、哪一行」，而目前大部分裝置的證據還沒有
> 完整到這個程度，所以大部分情況下會直接跳過套用這步，而不是真的建置失敗。這兩點的完整
> 根因分析跟證據，我準備了三張備用投影片，其中一張還會講最早想直接用 Vision 模型讀圖的
> 那段失敗經驗。

---

## Slide 8 — 未來方向（Future Direction）　`40s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Roadmap slide.
Layout: horizontal 5-step roadmap (boxes connected by arrows), first 2 steps
highlighted as "next up", last 3 muted as "downstream".

Header: "Future direction"

Roadmap steps (left to right):
  Step 1 [next up]: "Improve source-anchor resolution (Phase 5/6)"
  Step 2 [next up]: "Patch auto-apply"
  Step 3 [downstream]: "Build success verification (bitbake compile check)"
  Step 4 [downstream]: "Full BSP porting"
  Step 5 [downstream]: "Functional testing on target hardware"

Caption strip: "Build-automation scaffolding already exists and runs today --
this roadmap closes the precision gap identified in the bottleneck slide, not
a rebuild from scratch."
```

### 講稿（繁體中文，~40 秒）

> 下一步最優先，是把 Phase 5、6 的來源定位解析能力補起來，讓每筆 patch 都能精準定位；
> 有這個基礎才能做到 patch 自動套用，接著跑建置驗證，再往後是完整 BSP porting，
> 最終在實體板子上做功能性測試。想強調：build automation 的骨架今天就能跑，
> 接下來要做的是補精準度缺口，不是重新打造。

---

## Slide 9 — Key Takeaways　`35s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Closing summary slide (recap, right before Q&A).
Layout: 4 short numbered takeaway lines, large and centered, no sub-bullets.

Header: "Key takeaways"

1. "Deterministic, evidence-first: hardware truth comes from the CAD netlist
   only -- AI is advisory, never the decision-maker"
2. "AI is fed the evidence, not asked to imagine it: schematic + BOM +
   knowledge base + real source, and every answer must cite what it used"
3. "345 net-level items -> 13 device-level issues, with full traceability from
   netlist to task, and a component-matching method reusable for every future
   board revision"
4. "Build-automation groundwork exists today; the next milestone is patch
   precision, then auto-apply -> build verify -> full BSP porting"
```

### 講稿（繁體中文，~35 秒）

> 快速總結四點：第一，整個工具的核心精神是「證據優先、deterministic」，硬體事實只從
> netlist 來，AI 不做決策；第二，但 AI 也不是空手作答——原理圖、BOM、知識庫、真實原始碼
> 都先餵給它，而且每一句話都要報出處；第三，人工要看的東西從 345 筆收斂成 13 個，每個結論都能回溯，
> 元件比對方法也可以沿用到未來任何一片新板子；第四，build automation 骨架已經在跑，
> 下一個里程碑是把 patch 精準度補起來，接著自動套用、驗證建置，最終走到完整 BSP porting。

---

## Slide 10 — Q&A　`10s`

### 簡報生成提示詞（英文，貼給工具）

```
Slide type: Closing Q&A slide.
Layout: large centered text, minimal decoration.

Main text: "Q & A"
Subtext (smaller, below): "Thank you for your time."
Optional footer: presenter contact placeholder "[[請填入聯絡方式/email，選填]]"
```

### 講稿（繁體中文，~10 秒）

> 以上是這次的報告，謝謝大家，開放提問。

---

# 備用／隱藏頁（技術細節，共 9 頁，不計入 7 分鐘主線）

> 排版建議：在簡報工具裡把這 9 頁緊接在對應主線頁「之後」，並設定成隱藏投影片
> （PowerPoint「隱藏投影片」/ Google Slides「跳過投影片」皆可）。平常放映不會秀出來，
> 只有被問到細節、或現場時間比預期充裕時，才手動切出來講。每頁對應關係：
>
> | 備用頁 | 主題 | 放在哪一頁之後 | 什麼問題會用到 |
> |---|---|---|---|
> | 4a | 架構詳解 I：硬體側（Phase 1–2） | 主線 Slide 3 | 「怎麼比對硬體的？」 |
> | 4b | 架構詳解 II：知識與規劃（Phase 3–4） | 主線 Slide 3 | 「怎麼決定要不要改軟體？」 |
> | 4c | 架構詳解 III：稽核與交付（Phase 5–7） | 主線 Slide 3 | 「產出到底有哪些？」 |
> | **4d** | **AI grounding pipeline（五種依據＋補件閉環）** | **主線 Slide 5** | 「AI 實際上讀了什麼？」 |
> | **4e** | **可信度設計：AI 草稿為何無法悄悄變成決策** | **主線 Slide 5** | 「AI 亂講怎麼辦？」← 最可能被問 |
> | **4f** | **Streamlit 工作台：整條流程的操作介面** | **主線 Slide 5** | 「工程師實際怎麼用？」 |
> | 7a | 瓶頸 I：元件重新編號（詳細） | 主線 Slide 7 | 「配對錯了怎麼辦？」 |
> | 7b | 瓶頸 II：patch 精準度與建置驗證（詳細） | 主線 Slide 7 | 「build automation 到哪了？」 |
> | 7c | 瓶頸 III：為什麼不用 Vision 讀圖 | 主線 Slide 7 | 「為什麼不直接用 AI 看圖？」 |

## Slide 4a [BACKUP] — 架構詳解 I：硬體側（Phase 1–2）

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Two-column technical deep-dive slide.
Layout: 2 columns, each a card with a phase header, goal line, compact bullets.
Monospace styling for file names.

Header: "Backup — Architecture detail I: building the hardware truth"

=== Column 1: PHASE 1 - HARDWARE GRAPH ===
Goal: "Turn raw CAD netlist files into a normalized, verifiable hardware graph"
Inputs: pstxnet.dat (net/pin connectivity), pstxprt.dat (component/refdes/
  hierarchy), pstchip.dat (part number/value/package metadata)
Key steps:
  - Parse all 3 files, build bidirectional index: net -> pins, component -> nets
  - Normalize reference designators, net names, power-rail aliases
  - Build a "pin signature" + "net neighbourhood fingerprint" per component
  - Special-case rules: NC never becomes a shared net, GND summarized,
    DNP/RFU/test-point/mounting-hole tagged (not treated as functional removal)
  - Quality gate: every net node resolves to a component + primitive; output
    is byte-for-byte reproducible from the same input
Output: baseline/wnc_board hardware_graph.json + validation_report.json

=== Column 2: PHASE 2 - DETERMINISTIC DIFF ===
Goal: "Compare the two hardware graphs and classify every change"
Matching strategy (two layers, both deterministic, no LLM):
  1. Confirmed mapping first: a reviewed, versioned board-mapping file
     (board_mapping.json) resolves known-equivalent parts instantly --
     e.g. baseline SoC "U1" == WNC board SoC "U600" (same iMX93 family, same
     306-pin package, shared DDR/eMMC/PMIC/USB/I2C pins), baseline "R9" ==
     WNC "R1001" (same functional topology)
  2. Everything else: auto-scored with fixed, reproducible weights --
     refdes 0.55, part number 0.25, primitive 0.20, value 0.10, package 0.10,
     identical pin set 0.10, net-neighbourhood Jaccard up to 0.35.
     Note the design point: refdes is the strongest SINGLE signal but is NOT
     identity -- a candidate must clear a 0.55 floor AND beat the runner-up at
     BOTH endpoints by a 0.08 margin, otherwise it stays unmatched and goes to
     the review queue instead of being guessed. That margin rule is what stops
     dozens of identical 0402 capacitors matching each other on generic
     metadata alone, and what lets a renumbered part (U1 -> U600) win on
     topology despite having a different refdes
Key steps:
  - "logical net folding": two net segments split by a series passive
    (resistor/ferrite/0-ohm) merged into one logical net
  - Deterministic review classifier (P1-P4) suppresses no-software-impact
    noise: power/ground/unnamed nets, nets only touching a removed connector
Output: hw_diff_report.json, hw_diff_review.json
```

### 講稿（繁體中文）

> Phase 1 把三個原始 CAD netlist 檔案變成正規化、可驗證的硬體圖譜：`pstxnet.dat` 負責
> net/pin 連線，`pstxprt.dat` 負責元件編號跟階層，`pstchip.dat` 負責料號跟封裝 metadata。
> 這階段建立雙向索引，做正規化，並替每個元件算出 pin 特徵跟 net 鄰居指紋，供 Phase 2
> 比對用；同時處理 NC、GND、DNP/RFU、test point 這些特殊狀態，避免被誤判成功能變更。
> 品質關卡確保同樣輸入一定能重現出一模一樣的圖譜。
>
> Phase 2 拿兩份圖譜做 deterministic 比對，分兩層：第一層先套用一份工程師審查、版本控管過
> 的元件對應表，已知的等價元件直接秒配對，像公版 SoC「U1」對到 WNC 板的「U600」，
> 或是公版電阻「R9」對到「R1001」；第二層，對應表沒有的部分，才用固定權重評分：
> 相同編號 0.55、料號 0.25、原件類型 0.20、值跟封裝各 0.10、pin 完全一致 0.10、
> net 鄰居相似度最高 0.35。這裡的設計重點是：**相同編號雖然是單一最重的訊號，但它不等於身分**
> ——分數要先過 0.55 這條線，還必須在兩端都贏過第二名 0.08 才會被接受，贏得不夠明確就直接
> 留在未配對、丟進人工覆核清單，不會硬猜。這條差距規則有兩個作用：擋掉幾十顆一模一樣的
> 0402 電容互相亂配，同時讓被重新編號的元件（U1 對 U600）可以靠拓樸贏下來、即使編號不同。
> 另外還有 logical net 摺疊機制，
> 把被串聯被動元件切開的同一條訊號摺疊回同一個邏輯 net。最後有 deterministic 的審查
> 分級，把電源、接地、未命名 net、或只連到已移除連接器這種雜訊自動降級，減少工程師工作量。

---

## Slide 4b [BACKUP] — 架構詳解 II：知識與規劃（Phase 3–4）

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Two-column technical deep-dive slide (same style as 4a).

Header: "Backup — Architecture detail II: from evidence to a software plan"

=== Column 1: PHASE 3 - KNOWLEDGE INDEX ===
Goal: "Build a versioned, citable evidence index from documents, not AI summaries"
Sources (priority order): Device Tree binding YAML (deterministic parse) >
  Kconfig/defconfig (deterministic parse) > datasheets/module manuals (text
  extraction with page/section locator) > BSP/U-Boot guides
Key rule: every later-usable claim traces back to a fixed location (document
  id + chunk id + page/line locator + confidence) -- free-text RAG chunks
  alone are never a decision basis
Output: knowledge_index.json, evidence_catalog.json, rag_chunks.json (optional)

=== Column 2: PHASE 4 - SYSTEM PLAN ===
Goal: "Decide IF a hardware change needs a software change, and what -- without
  over-inferring"
Reasoning chain (cannot skip a step): hardware diff -> capability inference ->
  software-relevant candidate (or no_software_action) -> knowledge-backed
  requirement -> plan item with preconditions
Actionability gate (ALL must hold for "direct_change", else downgraded):
  1. topology + component identity confirmed
  2. applicable binding/BSP spec confirmed for this kernel/U-Boot version
  3. required parameters available (bus, address, IRQ, GPIO polarity, supply)
  4. no unresolved DNP/RFU/assembly-state precondition
  5. traceable to a hardware evidence ID AND a knowledge evidence ID
Advisory-only grounding helpers (feed the LLM prompt, never the gate above):
  BOM / schematic-page / knowledge-base / datasheet / live-source lookups --
  full detail on backup slide 4d
Human-in-the-loop: device_aggregator groups net-level items into one IC-level
  issue per device; decision_ledger folds engineer sign-offs back in; LLM only
  drafts rationale for still-uncertain devices, never marks one confirmed
Board-level nets (a distinct device class): nets that changed but reach NO
  owning IC -- GPIO/pinctrl, oscillator, misc board wiring -- are folded into
  board_net_group devices. They carry no six-field evidence gate (there is no
  single part to identify), so they are routed on their signals alone: a group
  with no signals at all is closed as no_action, otherwise it still goes to a
  human and still gets the same AI-grounded draft. A separate, lighter review
  lane exists for any group that IS auto-closed, writing to its own ledger
  (review_item_ledger.json) that can never alter decision_state / gate / Jira.
Output: system_plan.json
```

### 講稿（繁體中文）

> Phase 3 建立「版本可辨識、可被引用」的證據索引，不是單純叫 AI 讀文件寫摘要。
> 優先順序：Device Tree binding YAML 跟 Kconfig 用 deterministic parser 直接解析；
> datasheet、模組手冊才用文字擷取，但一定保留頁碼跟章節位置。任何後續會被引用的主張，
> 都必須能回到來源文件的固定位置，向量檢索找到的文字也不能直接當決策依據。
>
> Phase 4 是推理最複雜的一段：判斷硬體差異需不需要改軟體、要改什麼，同時不能過度推論。
> 有一條不能跳階的推理鏈，最後要判定成「可直接變更」，必須同時滿足五個條件——拓樸與身分
> 確認、binding 對這個核心版本適用、必要參數齊全、沒有未解決的裝配前提、而且能回溯到硬體
> 跟知識兩種證據，任何一項不滿足就降級，絕不自動生成變更。這裡也有一組「輔助性 grounding」
> 工具，只餵給 LLM 當額外上下文，不會影響上面的判定門檻：像是查 BOM 拿真實料號跟 DNP
> 狀態、搜尋原理圖頁面、還有先查 Phase 5 本地掃描結果、真的查不到才即時連遠端 grep 原始碼。
> 最後有人機協作機制：把零散 net 級項目摺疊成裝置級議題，工程師確認過的決策折回來，
> LLM 只能替不確定的裝置草擬理由，永遠不能自己判定確認。
>
> 這裡有一類特別的裝置要說明：有些 net 改了，但它連不到任何一顆可辨識的 IC——像 GPIO/pinctrl、
> 石英振盪器、其他板級走線。這些會被摺疊成「板級網路群組」。因為根本沒有單一元件可以識別，
> 它們拿不到六欄證據閘，所以改用「有沒有訊號」來判斷：完全沒有訊號的群組直接結案為無動作，
> 有訊號的還是會送到工程師面前，一樣拿得到 AI 有依據的預答。另外對於被自動結案的群組，
> 還有一條獨立的輕量複核線，結果寫進自己的帳本，永遠不會動到決策狀態、證據閘或 Jira。

---

## Slide 4c [BACKUP] — 架構詳解 III：稽核與交付（Phase 5–7）

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Three-column technical deep-dive slide (narrower columns, 3-4
bullets max per column).

Header: "Backup — Architecture detail III: verifying against real source"

=== Column 1: PHASE 5 - SOURCE SCAN ===
Goal: "Know both what's WRITTEN in source and what's EFFECTIVE for one board
  target"
Two layers: source_code_inventory.json (declaration layer, file+line for every
  DTS node/Kconfig symbol) vs source_resolution_graph.json (resolves: board
  target -> defconfig -> Kconfig closure -> DTS/overlay include chain ->
  property override chain -> effective node status)
Identity key: compatible + parent bus/path + reg (not just "compatible")
Optional: baseline BSP source as reference-only layer (porting template +
  removal-decision ground truth) -- never the audit target itself

=== Column 2: PHASE 6 - CODE AUDIT ===
Goal: "Compare the System Plan against the ACTUAL effective source"
Final classes: matched / add / modify / remove (high-bar, custom-board-only) /
  review_required / blocked
Patch Drafter (optional): every suggested_patch is grounded in the REAL fetched
  file -- the LLM only supplies a small changed block, the diff itself is
  always computed by a deterministic diff engine, so it's always a structurally
  valid, git-apply-able unified diff regardless of model output quality
Trigger gate: only drafts for tasks already human-confirmed (auto_task) or
  already actionable (add/modify) -- never for evidence-insufficient items

=== Column 3: PHASE 7 - ENGINEERING REPORT & DELIVERABLES ===
Goal: "Assemble everything into one traceable report -- no new conclusions"
Readiness: actionable / review_required / blocked_upstream
Decision routing (deterministic): auto_task / needs_confirmation / no_action
Automation-difficulty label (deterministic, a THIRD orthogonal axis): easy /
  medium / hard -- "how likely is unattended AI-driven build automation to
  succeed here?" Reuses the same signals as the action classifier so it can
  never disagree with it; WiFi/WLAN-flavoured devices are bumped up a level
Traceability chain per item: hardware_change -> plan -> audit -> task
Outputs:
  - engineering_report.json/.md
  - device_preview_report.html -- supervisor-facing, self-contained, one row per
    DEVICE with X/6 evidence completeness and a collapsible Phase 1->7
    provenance trail joining all seven artifacts
  - Jira dry-run export (ready / investigation counts, labels)
  - suggested_patch drafts, downloadable individually or as a .patch zip
  - software_change_handoff.json/.md -- a machine-readable handoff for the NEXT
    tool/agent in the BSP-porting chain: what to change, how, why, with evidence
LLM here only rewrites executive-summary PROSE -- cannot add a count, device,
  or conclusion
```

### 講稿（繁體中文）

> Phase 5 分清楚原始碼裡「寫了什麼」跟在指定 board target 下「實際生效什麼」——因為
> 常常有 node 定義在共用檔案裡，但被某個板子關掉。所以會把「有效設定」整條鏈解出來，
> 從 board target 一路解到最終生效狀態，身分比對也不只看 compatible，還看掛在哪個 bus
> 跟 reg 位址。也可以選擇性提供公版 BSP 原始碼當參考層，當作移植樣板或刪除判定的依據，
> 但公版原始碼永遠不是稽核對象本身。
>
> Phase 6 把 System Plan 拿去跟 Phase 5 掃出來的實際有效設定比對，產生 matched、新增、
> 修改、刪除、需確認、或卡住這幾種結論，刪除是門檻最高的結論。這裡有一個選用的 Patch
> Drafter，每一筆建議 patch 都是對照真實抓回來的原始檔案內容產生的——LLM 只提供一小段
> 修改內容，實際的 diff 永遠是由一個 deterministic 的比對引擎去對照真實檔案算出來的，
> 所以不管 LLM 表現好壞，產出的都是格式正確、可以直接 `git apply` 的 unified diff。
> 而且這個草擬機制只會對已經人工確認、或已經判定可動作的任務起草，不會對證據不足的項目
> 亂生成。
>
> Phase 7 把前面所有階段彙整起來，**不重新推導任何結論**，給出整體就緒狀態、目前卡在哪裡、
> 還有從硬體差異到最終任務的完整追溯鏈，也有 deterministic 的三態決策路由。這裡還多了
> 第三個獨立的判斷軸：自動化難度，簡單／中等／困難——問的不是「要不要改」，而是
> 「讓自動化無人值守地改完再建置，成功機率高不高」，而且刻意重用既有分類器的訊號，
> 所以不可能跟報告上的結論打架；訊號裡有 WiFi/WLAN 字樣的還會自動調高一級，因為經驗上
> 那類常牽涉晶片跟韌體細節。
> 產出有五種：工程報告、一份給主管看的自包含 HTML 裝置報告（每個裝置顯示六項證據補齊幾項，
> 還可以展開 Phase 1 到 7 的完整推導軌跡）、Jira 匯出、patch 草稿（可以單獨或打包下載）、
> 以及一份給「下一個工具或 AI」用的交接檔——要改哪些軟體、怎麼改、理由跟證據都在裡面，
> 這一份就是通往自動化 BSP porting 的接口。這裡的 LLM 一樣只重寫執行摘要文字，
> 不能新增任何數字、裝置或結論。

---

## Slide 4d [BACKUP] — AI grounding pipeline（五種依據 + 補件閉環）

> 主線 Slide 5 的技術展開版。被問到「AI 到底看了什麼」「為什麼一次要一萬多個 input token」
> 「找不到資料怎麼辦」時翻這頁。

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Technical deep-dive on one subsystem.
Layout: top 2/3 = a 5-row table (source | how it's retrieved | deterministic or
model | measured hit rate); bottom 1/3 = a 4-step closed-loop diagram
(arrows in a cycle).

Header: "Backup — What the AI reads before it answers, and what happens when it
can't find anything"

=== TOP: THE FIVE GROUNDING SOURCES (all retrieval is deterministic) ===
| Source | Retrieval | Hit rate (13 devices) |
| Schematic pages | Page classifier picks schematic pages, plain text search
    scores them by refdes/net-name hits, top pages rasterised to PNG and
    attached to the call (max 3). For a "modify" device the budget is SPLIT
    across baseline AND custom board so the model can visually diff them | 13/13 |
| BOM rows | Both export formats parsed to {refdes -> facts}: MPN, DNP/assembly
    state, value, footprint, vendor | 10/13 |
| Knowledge base | Keyword-scored search over Phase-3's chunk index, covering
    EVERY uploaded category (BSP docs, DT bindings, Kconfig, module docs) |  8/13 |
| Datasheet / Ref. Manual | On-demand keyword-scored page search across the
    datasheet PDFs; the resolved MPN is used as a search token so a part's own
    datasheet can out-score a huge unrelated SoC manual | 7/13 |
| Live source | Phase-5's already-scanned DTS/U-Boot declarations FIRST (file +
    line range, no network); live remote `grep -rn` over the WNC kernel/U-Boot
    tree only as fallback, and only when the check text actually needs it | 7/13 |

Callout: "Retrieval is 100% deterministic. The model never chooses what evidence
exists -- it only reads what the pipeline put in front of it, and must cite it."

=== BOTTOM: THE CLOSED LOOP WHEN GROUNDING COMES BACK EMPTY ===
  1. "AI (or, with the model offline, a pure deterministic check) names the
      missing document category"
  2. "One click: binding-shaped hints are searched for and fetched straight off
      the remote source tree; anything else is queued for upload"
  3. "The knowledge-upload page shows the outstanding request list"
  4. "Re-index -> next run the same question is answered and cited"
  --> back to 1

Footer note: "The missing-document hint is model-independent by design -- it
still works with the API key unset, because it is a pure read of which lookups
returned nothing."
```

### 講稿（繁體中文）

> 這頁把 AI 助手拆開來看。五種依據，全部由 deterministic 的檢索程式抓來，模型不能決定
> 「有哪些證據存在」，只能讀管線放到它面前的東西，而且必須引用。
>
> 原理圖：先用頁面分類器挑出真正是電路圖的頁，再用元件編號跟 net 名稱做文字搜尋評分，
> 最高分的頁轉成圖片附進呼叫，最多三張。如果這個裝置是「修改」類型，圖片配額會拆成
> 公版跟客製板各一張，讓模型直接對照著看差在哪——像「比對 baseline 跟 WNC 的 regulator
> rail 或 IRQ 腳位」這種檢查就是這樣答出來的。
>
> BOM：兩種匯出格式都解析成「元件編號對應到事實」，包含真實料號、有沒有免裝、值、封裝、廠商。
> 知識庫：搜 Phase 3 已經建好的 chunk 索引，涵蓋工程師上傳過的每一類文件。
> Datasheet：即時做關鍵字評分搜尋，而且會把查到的真實料號當搜尋詞——不然一個泛用的編號
> 會讓幾千頁的 SoC 手冊光靠頁數就贏過那顆料自己的 datasheet。
> 原始碼：優先用 Phase 5 已經掃好的宣告，有檔案跟行號、完全不用連網；掃不到、而且這題
> 確實需要看原始碼，才即時連遠端 grep。
>
> 下面是找不到資料時的閉環：AI 會直接說缺哪一類文件；如果看起來像 device-tree binding，
> 按一下就從遠端原始碼樹搜尋並下載回知識庫，不是的話就排進待上傳清單；知識上傳頁會列出
> 這些待補項目；重建索引之後，下次同一題就答得出來、而且有出處。
> 特別說明一點：這個「缺什麼文件」的判斷是刻意做成不依賴模型的——它只是單純檢查哪幾種
> 檢索回傳空結果，所以就算 API key 沒設定、AI 完全停用，這個功能照常運作。

---

## Slide 4e [BACKUP] — 可信度設計：AI 草稿為何無法悄悄變成決策

> **這頁是 Q&A 保險。**「AI 會不會亂講／工程師會不會直接照單全收」幾乎一定會被問到，
> 被問到就翻這頁。

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Trust / safeguards slide.
Layout: 5 numbered rows, each "SAFEGUARD" headline + one-line mechanism, with a
small lock/shield icon per row. Bottom: one full-width closing statement.

Header: "Backup — Why an AI draft can never silently become a decision"

1. "Cite or stay silent": "Every drafted answer carries a grounded_in citation,
   and the reviewer can expand the RAW evidence it used -- the actual schematic
   page image, the actual BOM row, the actual file:line -- side by side with the
   draft. Verification is one click, not an act of faith."
2. "Drafts default to UNRESOLVED": "A pre-filled answer defaults to status
   '仍不確定', never '已回覆'. Accepting it is an explicit, separate human action."
3. "Rubber-stamp detector": "If the submitted reply is byte-identical to the AI
   draft, the UI warns the engineer that they may have mis-clicked -- an
   accepted draft is flagged, not laundered into a human decision."
4. "Honesty is prompted for, and enforced structurally": "The prompt forbids
   claiming source-level confirmation when no source excerpt was retrieved --
   it must fall back to 'what you still need to confirm' plus a missing-file
   hint instead of guessing."
5. "Separate ledgers, separate blast radius": "Board-level net reviews write to
   their own ledger and can never change decision_state, the evidence gate, or
   the Jira export. Build-verification results likewise never count as sign-off."

Closing statement (full width, emphasised): "The AI can save the engineer an
hour of reading. It cannot spend their signature."
```

### 講稿（繁體中文）

> 這頁回答一個一定會被問的問題：AI 亂講怎麼辦？答案不是「模型很準」，而是「就算它講錯，
> 也走不到決策」。五道防線。
>
> 第一，每一則草稿都必須報出處，而且工程師可以把 AI 引用的原始依據直接展開——原理圖那一頁的
> 圖、BOM 那一列、原始碼那幾行，就跟草稿並排放在一起。查證是按一下，不是靠信任。
> 第二，AI 預答的預設狀態是「仍不確定」，絕對不會是「已回覆」；要採用它，是一個明確、獨立的
> 人為動作。
> 第三，如果工程師送出的回覆跟 AI 草稿一字不差，介面會直接跳警告，提醒他確認這真的是他的
> 判斷、而不是誤按。
> 第四，提示詞裡明文禁止在沒有抓到原始碼片段時宣稱「已從原始碼確認」，只能誠實地寫出
> 「你還需要確認什麼」加上缺哪份文件。
> 第五，權限範圍是分開的：板級 net 的複核結果寫進獨立帳本，永遠不會改變決策狀態、證據閘門
> 或 Jira 匯出；建置驗證的結果同樣不等於工程師簽核。
>
> 一句話總結：AI 可以幫工程師省下一小時的查資料，但它不能替他簽名。

---

## Slide 4f [BACKUP] — Streamlit 工作台：整條流程的操作介面

> 被問到「這東西工程師實際怎麼用／要不要會寫程式」時翻這頁。

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Product/UI overview slide.
Layout: left = a vertical 9-step sidebar mock (the actual page list); right =
3 stacked "workbench feature" cards.

Header: "Backup — It ships as a workbench, not a script"

Left — THE 9 PAGES (as a sidebar mock):
  1 Overview / connection      2 Netlist upload
  3 Schematic & BOM upload     4 Knowledge upload
  5 Execution context          6 Pipeline run
  7 Decision / sign-off queue  8 Report viewer
  9 Settings (host + source paths)

Right — WORKBENCH FEATURES:
  Card 1 — "Guided flow, not a menu": "A progress strip derives which steps are
    actually done from artifact presence alone, and offers a one-click jump to
    the next incomplete step -- no engineer has to know the phase order."
  Card 2 — "Background job runner + staleness detection": "Long runs (pipeline,
    AI batch, remote build) run as tracked background jobs with a live log tail;
    every stage compares output vs. input timestamps and warns when a result is
    stale -- e.g. 'decisions changed but not yet re-run'."
  Card 3 — "Reproducibility is captured, not typed": "Execution context
    (kernel/U-Boot branch + commit, target dtb) is auto-detected over SSH from
    the real git HEAD and build output, so every artifact records exactly which
    source tree it was judged against."

Bottom strip: "Zero CLI required for the normal path -- every CLI entry point
also exists as a button."
```

### 講稿（繁體中文）

> 這個專案交付的不是一支腳本，是一個工程師可以直接操作的工作台，總共九頁。
>
> 第一，它是引導式的流程，不是一堆功能選單：進度條完全從「產物檔案存不存在」推導出哪幾步
> 真的做完了，還會直接給一個按鈕跳到下一個沒做完的步驟，工程師不需要知道七個 phase 的順序。
> 第二，長時間的工作——跑整條管線、批次產生 AI 建議、遠端建置——都是背景工作，畫面上有即時的
> log 尾巴可以看；而且每個階段都會比對產物跟輸入的時間戳，過期就跳提示，例如「決策已經改了
> 但還沒重跑」，避免有人看著舊報告做決定。
> 第三，可重現性是自動抓的而不是手打的：kernel 跟 u-boot 的分支、commit、還有目標 dtb，
> 都可以直接從遠端主機的 git HEAD 跟 build 產物偵測出來，所以每一份產物都明確記錄了
> 它是對照哪一棵原始碼樹判斷的。
> 一般流程完全不需要用到命令列，每個 CLI 進入點在介面上都有對應的按鈕。

---

## Slide 7a [BACKUP] — 瓶頸與解法 I：元件重新編號（詳細版）

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Problem -> Solution slide (single bottleneck, detailed).
Layout: top half "THE BOTTLENECK" with a before/after diagram (two components,
different refdes, same footprint/net, dashed "same part" line); middle "THE
SOLUTION" as a 2-tier flow; bottom "WHEN IT'S GENUINELY UNCLEAR" callout.

Header: "Backup — Bottleneck I: the same part, a different name"

Top — THE BOTTLENECK:
  "The custom board's layout was renumbered during re-spin, so baseline and
  WNC reuse the exact same functional component under a DIFFERENT reference
  designator."
  Example: "Baseline SoC 'U1'  <-- same iMX93 chip -->  WNC board SoC 'U600'"
  Consequence: "A naive text/refdes diff misreads this as 'U1 removed' +
  'U600 added' -- a false finding instead of zero real change."

Middle — THE SOLUTION (2 tiers, deterministic, no LLM):
  Tier 1: "Confirmed mapping file (engineer-reviewed, versioned) resolves
    known-equivalent parts instantly -- e.g. U1==U600 (same package, same
    shared DDR/eMMC/PMIC/USB/I2C pins), R9==R1001 (same functional topology)"
  Tier 2: "Everything not in that list is auto-scored by part number +
    primitive + value + package + pin signature + net-neighbourhood
    similarity -- accepted only if the top candidate clearly beats the
    runner-up, else left unmatched"

Bottom — WHEN IT'S GENUINELY UNCLEAR (small evidence callout):
  "Real example from this dataset: baseline 'R45' (4.7k resistor) and custom
  'R700' (a DNP 10k position) sit on the same modified net -- but they are
  NOT the same part. The matcher correctly leaves them unmatched
  ('no_unambiguous_component_match') instead of guessing a false equivalence."
Caption: "Unmatched/ambiguous cases route to the human review queue; once an
  engineer confirms one, it is added to the mapping file for every future run."
```

### 講稿（繁體中文）

> 公版跟 WNC 客製板常常出現「同一顆元件、同一個功能，但編號完全不一樣」的狀況，連 SoC
> 本身都是如此：公版的 U1 到 WNC 板變成 U600，如果只看編號比對，會誤判成「刪除 U1、
> 新增 U600」，但硬體根本沒變。
> 解法分兩層，全部是 deterministic、不靠 LLM：第一層是一份工程師審查過、有版本記錄的
> 元件對應表，已知等價的元件直接秒配對，像 U1 對 U600（同封裝、共用 DDR/eMMC/PMIC/USB/I2C
> 腳位）、R9 對 R1001（功能拓樸相同）；第二層，對應表沒收錄的部分，才用料號、原件類型、
> 值、封裝、pin 特徵、net 鄰居相似度做加權評分，而且候選配對一定要明顯贏過第二名才會
> 被接受，沒有就留在未配對。
> 這裡也老實秀一個「真的判斷不出來」的真實案例：這次資料裡，公版的 R45（4.7k 電阻）跟
> 客製板的 R700（一個 DNP 免裝的 10k 位置）剛好都在同一條被改過的 net 上，但它們其實
> 不是同一顆料——系統正確地把它們留在未配對狀態，而不是硬猜成同一顆。未配對或不明確的
> 案例會進到人工覆核清單，工程師確認之後，就會補進對應表，下次執行就能直接秒配對。

---

## Slide 7b [BACKUP] — 瓶頸與解法 II：Patch 完整度與建置驗證（詳細版）

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: Problem -> root-cause chain -> current-status slide.
Layout: top "THE BOTTLENECK" one-liner, middle a vertical root-cause chain (4
boxes, down arrows), bottom "CURRENT STATUS" evidence callout styled like a
log/JSON snippet.

Header: "Backup — Bottleneck II: patch drafts aren't precise enough to auto-apply yet"

Top — THE BOTTLENECK:
  "The build-automation pipeline (patch draft -> git worktree -> apply patch
  -> bitbake compile) already runs end to end, but the 'apply patch' step
  currently SKIPS for almost every task."

Middle — ROOT CAUSE CHAIN (top to bottom):
  Box 1: "Applying a patch safely needs a precise target file + line anchor"
  Box 2: "That anchor only exists when the per-device audit resolved a real
    'observed' source location (Phase 5/6) -- and today apply-patch only
    supports the DTS format, not Kconfig yet"
  Box 3: "Most current devices don't yet have that fully-resolved evidence --
    the gap is upstream evidence completeness, not the patch-diffing logic
    itself (every diff IS computed against the real fetched file)"
  Box 4: "Result: apply-patch step gracefully SKIPS ('no target_file/anchor'),
    it does not fail the build -- the build succeeds without the patch"

Bottom — CURRENT STATUS (styled like a small code/log snippet):
  "Real build-verification records, all 13 devices attempted:
   - 13 / 13 devices reach 'bitbake exit 0 (linux-imx clean+compile succeeded)'
   - 0 / 13 ever reached patch_applied: true
   e.g. device DEV-SW600, recipe linux-imx:
     { patch_applied: false, success: true,
       summary: 'bitbake exit 0 (clean+compile succeeded)' }
   -> Confirms both halves of the story: the build path is stable across every
   device, and patch application -- not build stability -- is the open gap.
   The log also records real transient failures that later recovered on re-run
   (SSH round-trip timeout, worktree HEAD resolution timeout, bitbake server
   unreachable), i.e. the retry/diagnosis path is exercised, not theoretical."

Side panel — WHAT ALREADY WORKS AROUND IT (3 short bullets, so the slide isn't
purely negative):
  - "Isolated by construction: every attempt runs on its own
    `wnc-automation/<device_id>` branch in its OWN git worktree, rooted at a
    base_ref pinned the first time that device was touched -- it never touches
    the shared checkout the Yocto build and other engineers are using"
  - "Build recipe empirically corrected: a bare `bitbake -c compile -f` FAILS on
    this BSP (the shared kernel-source tree is left non-pristine by earlier
    builds), so the runner reproduces the team's own proven clean+compile
    sequence -- still cheap: a spike run reused sstate for 453 of 454 tasks"
  - "Failed builds are triaged, not dumped: the log tail is pattern-matched into
    a plain-language likely cause (missing dependency, missing header, link
    error, patch didn't apply, disk full, permissions)"

Honesty callout (small, at the very bottom): "The UI states plainly that a green
build only proves the recipe's CURRENT shared source tree compiles -- it does
NOT yet prove this device's proposed change compiles. Overstating that would be
the easiest and most damaging thing to get wrong here."
```

### 講稿（繁體中文）

> 這是目前還沒解決、卡住的部分。build automation 這條路——套用建議 patch、開 git
> worktree、跑一次 bitbake 建置——已經可以端到端跑起來，但「套用 patch」這一步，
> 對絕大部分任務目前是直接跳過。
>
> 根因是這樣：要安全套用一個 patch，需要精準的目標檔案跟行號錨點；這個錨點只有在
> Phase 5、6 已經解析出真實的「觀察到的原始碼位置」時才會存在——而且目前套用機制只支援
> DTS 格式，Kconfig 還沒支援；目前大部分裝置的證據還沒完整到這個程度，所以問題根源是
> 上游證據不夠完整，不是 patch 產生的邏輯不好——事實上每一筆 diff 都是對照真實抓回來的
> 檔案內容算出來的，格式上一定是正確的。結果就是套用這步會優雅跳過，附上「缺少目標檔案／
> 錨點」的說明，而不是讓建置真的失敗。
>
> 這裡附上實際的建置驗證紀錄，而且不是單一一筆——**13 個裝置全部都跑過建置，13 個全部
> `bitbake exit 0` 建置成功；但沒有任何一個裝置的 `patch_applied` 是 true。**
> 舉其中一筆為例：裝置 DEV-SW600、linux-imx 這個 recipe，`patch_applied` 是 false，
> 但 `success` 是 true。這兩個數字合起來剛好證實了現況的兩半：建置路徑在每個裝置上都穩定，
> 而真正的缺口是 patch 還沒辦法精準套用——這也是未來方向要優先解決的問題。
> 紀錄裡也留下了真實的暫時性失敗以及重跑後復原的過程，像是 SSH 逾時、worktree 解 HEAD
> 網路逾時、bitbake server 連不上；換句話說重試跟診斷這條路是真的被走過，不是紙上談兵。
>
> 不過這條路上已經解決的部分也值得講三點。第一，隔離性：每一次嘗試都跑在自己的
> `wnc-automation/裝置編號` 分支、而且是獨立的 git worktree，起點固定在第一次處理這個裝置時
> 記錄下來的 commit，不會用當下的 HEAD——所以絕對不會動到 Yocto 跟其他工程師正在用的那份
> 共用 checkout，重跑幾次起點都一樣。第二，建置指令是實測修正過的：一開始照計畫直接下
> `bitbake -c compile -f` 會失敗，因為這個 BSP 的共用 kernel 原始碼樹會被先前的建置弄髒，
> make 會直接拒絕；所以改成重現團隊自己 build.sh 裡先 clean 再 compile 的做法。這樣還是很
> 便宜——實測 454 個任務裡有 453 個直接重用 sstate，只有這個 recipe 自己重編。
> 第三，建置失敗不是丟一堆 log 給人看：系統會比對 log 尾巴的已知樣式，翻譯成白話的可能原因，
> 像是缺依賴、缺標頭檔、連結失敗、patch 套不上去、磁碟滿了、權限不足。
>
> 最後一點我想特別強調：介面上明確寫著「建置成功只代表這個 recipe 目前共用的原始碼樹編得過，
> 還沒有驗證這個裝置提議的改動本身」。這種地方誇大是最容易也最傷的，所以我們選擇直接寫清楚。

---

## Slide 7c [BACKUP] — 瓶頸與解法 III：為什麼不從 Vision 模型讀圖開始

### 簡報生成提示詞（英文，貼給工具）

```
[BACKUP SLIDE — not part of the main 7-minute flow]
Slide type: "Path not taken" retrospective slide.
Layout: top "THE EARLY ATTEMPT" one-liner + a small 2-column cost/time table;
middle "WHY IT DIDN'T WORK" (2 bullets); bottom "THE PIVOT" one-liner.

Header: "Backup — Bottleneck III: the Vision-model detour, and why we dropped it"

Top — THE EARLY ATTEMPT:
  "Before the CAD-netlist pipeline, the first prototype used a Vision LLM to
  read schematic PDFs directly: annotate components/pins on the page image,
  then reconstruct a netlist from the annotations."

Cost/time table:
  | Board            | Pages | Time    | Cost (USD) |
  | NXP baseline EVK  | 8     | 57 min  | ~$2.5      |
  | WNC custom board  | 14    | 70 min  | ~$4.1      |

Middle — WHY IT DIDN'T WORK (the real blocker was trust, not cost):
  - "Connection confidence was too low: cross-page nets, junctions, and
    crossing traces are easy for page-image reading to misjudge"
  - "Vision is useful as supporting evidence, but not reliable enough to be
    the authoritative source of electrical connectivity"

Bottom — THE PIVOT:
  "Core strategy moved from 'read the drawing' to 'read the CAD export':
  the PST netlist bundle gives component/pin/net relationships directly, no
  need to infer connectivity from a page image. This makes parsing and
  comparison deterministic, reproducible, and fast -- with zero LLM cost for
  connectivity analysis itself."

Closing line (emphasised — this is the point of the slide):
  "Vision was DEMOTED, not deleted. It may no longer DEFINE connectivity -- the
  CAD netlist does that. But it is now the fastest way to ANSWER a reviewer's
  question about a specific page: read a pull value, a polarity mark, an I/O
  voltage label. Wrong job, right tool -- the technique only became useful once
  we stopped asking it to be the source of truth. That is exactly the role it
  plays in the AI review assistant today (main slide 5)."
```

### 講稿（繁體中文）

> 這是一個「試過但沒有走下去」的路。專案最早的原型，是直接用 Vision 模型讀原理圖 PDF：
> 先在圖面上標註元件跟 pin 腳，再由標註結果重建出一份 netlist。公版 NXP EVK 共 8 頁，
> 花了 57 分鐘、大約 2.5 美元；WNC 客製板共 14 頁，花了 70 分鐘、大約 4.1 美元。
>
> 但真正的問題不是時間或費用，而是連線結果的可信度不夠。跨頁的連線、junction、還有線路
> 交叉，都很容易在 PDF 圖面判讀時被誤判——Vision 可以當輔助證據，但不能當成電氣連線的
> 權威來源。
>
> 所以我們把核心策略從「讀圖面」改成「讀 CAD 匯出檔」：PST netlist bundle 直接提供
> 元件、pin、net 的關係，不需要再從圖面推測連線，這讓解析跟比較具備 deterministic、
> 可重現、而且快速的特性，連線分析本身也完全沒有 LLM 成本。
>
> 但這裡我想講一個轉折，因為它其實是這個專案學到最有價值的一課：**Vision 是被降職，不是被
> 刪除**。它不能再「定義」連線關係，那是 CAD netlist 的工作；可是它現在是回答工程師「這一頁
> 上面到底畫了什麼」最快的方式——讀一個上拉電阻值、一個極性標記、一個 I/O 電壓標註。
> 同一個技術，換一個職位就變得可靠。前面 Slide 5 講的 AI 審查助手，裡面讀原理圖那一段，
> 用的就是這段失敗經驗留下來的東西。

---

## AI 使用量實測數據（供 Slide 4「執行成果」與 Slide 5「AI 審查助手」引用）

> **這一節的數字全部是實測全量，不是抽樣外推。** 資料來源是
> `data/output/llm_usage_log.jsonl` 的完整加總（2026-08-07，模型 `claude-sonnet-5`，
> 計價：Input $5 / Cached Input 5m-write $6.25 / Cached Input 1h-write $10 /
> Cached Input hit $0.5 / Output $25，皆為每 1M tokens）。
> 被問到「這是估的還是真的跑過？」時，答案是：**整批真的跑完了。**

### 整體流程（實測全量：一次完整 `--llm-uncertain` 批次 + 1 次報告摘要）

| 項目 | 實測值 |
|---|---:|
| 總呼叫次數 | **16 次**（15 次 `assist_blocking` + 1 次 `summarize`） |
| 總費用 | **$2.3755 USD** |
| 總耗時 | **12.2 分鐘** |
| 總 input tokens | 193,665 |
| 總 output tokens | 56,288 |

### 單一裝置（`llm_assist.assist_blocking`，15 次呼叫的平均）

| 項目 | 平均值 |
|---|---:|
| Input tokens | **12,869** |
| Output tokens | 3,728 |
| 耗時 | 48.3 秒 |
| 費用 | **$0.1575 USD** |

另一個呼叫點 `llm_narrative.summarize`（Phase 7 執行摘要重寫）只跑一次，量級小到可以忽略
（約 600 input / 370 output、9 秒、$0.012）。

### ⚠ 一定要準備的追問：「為什麼一次呼叫要一萬多個 input token？」

這個數字**不是浪費，正好是 Slide 5 的證明**。平均 12,869 個 input token 的組成是：

- 附進去的**原理圖頁面圖片**（最大宗，最多 3 張，`modify` 類裝置會同時附公版與客製板兩張）
- **知識庫段落**（最多 3 段，每段上限 1,500 字）
- **datasheet / Reference Manual 頁面文字**（最多 3 頁，每頁上限 2,000 字）
- **真實原始碼片段**（Phase 5 宣告 + 遠端 grep 命中，最多 80 行）
- BOM 欄位、裝置身分、net 清單、設計檢查題目（占比很小）

講法建議：
> 「如果我只把問題丟給模型，一次呼叫大概幾百個 token、幾分錢就結束了。這裡平均是一萬三千個，
> 因為那裡面裝的是原理圖、datasheet 頁、知識庫段落跟真實原始碼。多花的那 0.15 美元，
> 買到的就是 24 項檢查裡有 22 項答得出來、而且報得出出處。**這是有依據的代價，不是浪費。**」

反過來也可以主動講成本上限：**整批 13 個裝置實際花了 2.38 美元、12.2 分鐘**，一片新板子
跑一次，遠低於一個工程師人工翻三份 PDF 的時間成本。

> 註：想重新產生這份數字，執行 `python run_ai_help.py --only-stale` 後，
> 從 `data/output/llm_usage_log.jsonl` 加總即可。前端 Streamlit「總覽」頁的
> 「🤖 AI 使用量與費用」區塊會即時顯示這份加總（見下方截圖提醒）。

---

## 截圖提醒（給你自己截圖用，不是提示詞）

簡報生成工具無法自己連進你的 Streamlit，圖要自己截。**主線只需要第 1 張**，其餘是備用頁用的。

1. **⭐ 必截 — Slide 5 右側 Frame（主線唯一截圖，也是全場最重要的一張）**：
   啟動 `streamlit run app.py` → 進入 **「決策 / 疑問確認」** 頁 → 展開任一待確認裝置 →
   **務必打開 `📎 顯示 AI 依據的原始資料`**，並在裡面按一張原理圖的「顯示」把圖 render 出來。
   要截到的畫面元素：AI 總結建議、設計檢查題目、預答文字、`📎 依據：…` 那一行引用，
   以及展開後真實的原理圖頁面 + `.dts` 程式碼片段。
   **這張圖的說服力來自「AI 說的話跟它的證據並排出現」——只截 AI 文字沒有意義。**

2. 備用頁 4d 可選：同一頁但把 `📎 顯示 AI 依據的原始資料` 完全展開，讓 BOM 表格、
   Reference Manual 段落、知識庫段落、原始碼片段都入鏡，用來證明五種依據真的都有。

3. 備用頁 4f 可選：左側完整 sidebar（九頁）+ 總覽頁的流程進度條與「下一步」按鈕。

4. 備用頁（AI 成本）可選：**「總覽 / 連線」** 頁 → 往下捲到 **「🤖 AI 使用量與費用」**
   區塊，展開至少一個 expander（例如「依元件/操作分類」）再截圖。
   ⚠ 這張已從主線降為備用——費用是內部運維指標，對聽眾的說服力遠低於第 1 張。

5. 備用頁 7b 可選：決策頁「可施工任務」區塊裡的建置驗證狀態列（含 `patch_applied` /
   建置成功訊息 / 推測原因），可直接佐證 7b 的 CURRENT STATUS 那段。

截好後插入對應投影片，取代 `[SCREENSHOT PLACEHOLDER ...]` 文字。
