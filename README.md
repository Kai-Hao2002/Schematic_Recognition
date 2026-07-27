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
 