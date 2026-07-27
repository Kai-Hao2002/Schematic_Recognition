# Phase 5 — Source Code Inventory & Source Resolution: 實作設計

> Status: design agreed 2026-07-27. Implementation tracked as milestones M1–M6 (see §6).
> Scaffold today: `src/phase5_source_scan/scanner.py` emits `status:"not_implemented"` stubs;
> `run_source_scan.py` CLI is wired (incl. `--baseline-linux-root`).

## 0. 核心決策:宣告層解析原始碼,有效層用 build 產物

Phase 5 產兩層(README §506, §517),兩層用**不同方法**:

| 層 | 檔案 | 要什麼 | 來源 | 理由 |
|---|---|---|---|---|
| 宣告層 | `source_code_inventory.json` | node/compatible/reg + `#include`/phandle 的**定義位置 (file:line)** | 解析原始 `.dts`/`.dtsi`/`Kconfig` | dtb 沒有 file/line/註解 |
| 有效層 | `source_resolution_graph.json` | override/overlay 套用後的**最終生效**值 | build 產物:`dtc -I dtb -O dts` 反編譯 `.dtb` + build 後 `.config` | build 已幫我們算完 cpp+dtc+Kconfig solver,不重造 |

**理由**:自行在 Python 重寫「cpp 展開 → dtc node 合併 / `&label` override / `/delete-node/` → overlay apply → 最終 status」既難又易錯。編出來的 `.dtb` 反編譯回來,就是完全解析、override/overlay 都套好的**有效樹**;`.config` 就是滿足所有 dependency 後的**有效 Kconfig**。

與 README Quality Gate 一致:沒有 build 產物(dtb/defconfig/commit)時,有效層整批標 `incomplete_resolution` → Phase 6 只能 `review_required`(README §559-560)。

**等待期**:反編譯/解析程式可用**公開 NXP EVK** 的 `.dtb`/`.dts` 當 fixture 開發測試;WNC 私有 source 到貨後只換 `--linux-root`。

## 1. 不變式(README §552-554)

- WNC source (`--linux-root`/`--uboot-root`) = `role:"audit_target"`(Phase 6 唯一稽核對象)。
- baseline source (`--baseline-*`) = `role:"reference"`(移植樣板 / 移除判定 ground truth,永不被稽核)。
- baseline 是 evidence 不是權威;結論仍須連回 evidence ID。
- baseline 缺失或版本不可比較時,WNC target 照常運作,baseline 自動略過。

## 2. 模組切分 (`src/phase5_source_scan/`)

```
scanner.py          # orchestrator(填 _build_inventory/_build_resolution)
schemas.py          # envelope + artifact builder(鏡像 phase4/schemas.py)          [M1]
provenance.py       # 每個 root 的 git commit / dirty / scan time                    [M1]
identity.py         # node identity 正規化(compatible+bus+reg)— Phase 6 共用       [M3]
dts_declaration.py  # 原始 .dts/.dtsi 掃描(file:line、#include、phandle 定義點)    [M3]
dts_resolution.py   # dtb 反編譯 → 有效樹;無 dtb → incomplete_resolution            [M4]
kconfig_scan.py     # 宣告:重用 phase3.parse_kconfig;有效:解析 .config            [M2]
uboot_scan.py       # U-Boot board config/defconfig/SPL/DTS(與 kernel 分開)        [M5]
```

重用:`kconfig_scan` 宣告層直接呼叫 `phase3_knowledge.structured_parsers.parse_kconfig`。
`identity.py` 給 Phase 6 `matchers.py` 共用,避免 identity 邏輯漂移。

## 3. 輸出 schema

### 3a. `source_code_inventory.json`(宣告層)

```jsonc
"data": {
  "declaration_layer": {
    "dts_nodes": [{
      "node_id": "<role>/<root_dts>#<path>",
      "path": "/soc/bus@42000000/lpi2c@44340000",
      "label": "lpi2c3",
      "compatible": ["nxp,imx93-lpi2c"],
      "reg": "0x44340000",
      "status_literal": "okay",        // 此檔字面值,非最終生效值
      "phandle_props": {"interrupts": true, "gpios": ["reset-gpios"],
                        "supplies": ["vdd-supply"], "clocks": true, "pinctrl": ["pinctrl-0"]},
      "defined_in": {"file": "arch/.../imx93-wnc.dts", "line_start": 150, "line_end": 173},
      "root_dts": "imx93-wnc.dts",
      "role": "audit_target"
    }],
    "dts_includes": [{"file": "imx93-wnc.dts",
                      "includes": [{"target": "imx93.dtsi", "line": 8, "kind": "cpp"}]}],
    "kconfig_symbols": [ /* parse_kconfig 產出 + defined_in */ ],
    "defconfig_settings": [{"symbol": "CONFIG_I2C_IMX", "value": "y",
                            "file": ".../imx93_wnc_defconfig", "line": 42}],
    "uboot": { /* 同結構,scope 分開 */ },
    "driver_match_tables": [{"compatible": "nxp,imx93-lpi2c",
                             "driver_file": "drivers/i2c/busses/i2c-imx.c", "line": 1387}]
  },
  "provenance": {"<root>": {"git_commit": "...", "git_dirty": false, "scanned_at": "..."}}
}
```

`status_literal` 命名紀律:強調它是字面值,防止 Phase 6 誤用宣告層當有效結論(README §532)。

### 3b. `source_resolution_graph.json`(有效層)

```jsonc
"data": {
  "board_target": {"board_name": "wnc_board", "kernel_defconfig": "...", "dtb": "imx93-wnc.dtb"},
  "resolution_source": "dtb_decompile",   // 或 "unavailable" → 整批 incomplete
  "effective_config": {
    "dts": {"nodes": [{
      "path": "/soc/bus@42000000/lpi2c@44340000",
      "identity": {"compatible": "nxp,imx93-lpi2c", "parent_bus": "/soc/bus@42000000", "reg": "0x44340000"},
      "effective_status": "okay",
      "effective_properties": {"interrupts": [], "vdd-supply": "&reg_3v3"},
      "child_devices": [{"identity": {}, "effective_status": "okay"}],
      "driver_binding_candidate": {"compatible": "nxp,imx93-lpi2c", "driver_file": "..."},
      "provenance_links": ["<decl node_id>"],
      "resolution": "complete"       // 或 "incomplete"
    }], "aliases": {}, "chosen": {}},
    "kconfig": {"source": ".config",
                "effective": [{"symbol": "CONFIG_I2C_IMX", "value": "y", "deps_satisfied": true}]},
    "uboot": {}
  },
  "unresolved": [{"kind": "missing_include", "file": "...", "target": "...", "reason": "..."}]
}
```

## 4. 各階段演算法

**DTS 宣告掃描 (`dts_declaration.py`)** — 行導向,不做語意合併:
- 括號深度追 node 開合;記 `path`(stack 組成)、`label:`、`compatible`、`reg`、`status`、phandle 類 property 是否存在,全帶 `defined_in{file,line}`。
- 收集 `#include`/`/include/` 建 include 圖;找不到 target → `unresolved`。
- `&label { … }` override 區塊記錄為 override-site,但**不套用**。

**DTS 有效解析 (`dts_resolution.py`)**:
1. 有 `.dtb` → `dtc -I dtb -O dts`(或 libfdt)→ 完全解析樹 → 抽 effective status/properties/identity。
2. 用 identity 把有效 node link 回宣告層 node_id(`provenance_links`)。
3. 查 `driver_match_tables` 決定 `driver_binding_candidate`。
4. 無 `.dtb` → `resolution_source:"unavailable"`,全 node `resolution:"incomplete"` + reason。

**Kconfig/defconfig (`kconfig_scan.py`)**:宣告重用 `parse_kconfig`;有效解析 `.config`/`include/config/auto.conf`,`deps_satisfied` 由宣告 depends 對照有效值。無 build → 只有宣告層。

**Provenance (`provenance.py`)**:每 root `git rev-parse HEAD` + `git status --porcelain` 判 dirty + scan time。取代 scanner 現有 `_probe_provenance` stub。

**U-Boot (`uboot_scan.py`)**:與 kernel 分開記錄(README §561),scope 用 `uboot`/`uboot_dts`。

## 5. identity 正規化 (`identity.py`,Phase 6 共用)

```
node_key   = normalize_path(path)
match_key  = (compatible_primary, parent_bus_path, reg)     # 主鍵
secondary  = interrupts | supply-phandle | pinctrl-group | label | alias
```
compatible 取最具體者為 primary,保留完整 list 供 fallback。與 Phase 6 `matchers.py` 用同一份。

## 6. 里程碑(全部可用公開 NXP EVK 在私有 source 到貨前完成)

| M | 內容 | 需要 |
|---|---|---|
| M1 | `schemas.py` + `provenance.py` + 填 `scanner` git provenance | 任何 git repo(本 repo 可測) |
| M2 | `kconfig_scan.py`(宣告重用 phase3 + defconfig) | 公開 NXP tree |
| M3 | `dts_declaration.py`(file:line)+ `identity.py` | 公開 EVK `.dts` |
| M4 | `dts_resolution.py`(dtb 反編譯) | 公開 EVK build 出的 `.dtb`(WSL2) |
| M5 | `uboot_scan.py` | 公開 uboot-imx |
| M6 | 串進 `scanner.run()`,拿掉 `not_implemented` | — |

## 7. 依賴
- `dtc`(device-tree-compiler):WSL2 `apt install device-tree-compiler`。有效層反編譯用;不在時降級 incomplete,不 crash。
- 宣告層純 Python,零額外依賴。
