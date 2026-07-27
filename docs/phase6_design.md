# Phase 6 — Source Code Audit: 實作設計

> Status: design agreed 2026-07-27. Milestones P6-M1..M5.
> Inputs: system_plan.json (Phase 4), source_code_inventory.json + source_resolution_graph.json
> (Phase 5), execution_context.json. Outputs: source_code_audit_report.json + software_tasks.json.

## 0. 核心原則(README §565-593)

- **先確認比較範圍,再分類。** 判定順序:①execution context / source commit / board target 完整? ②hardware+knowledge evidence 足夠? ③plan preconditions 滿足? ④entity 在有效設定中解析? ⑤expected vs observed 以 semantic identity 比對? ⑥才輸出結果。
- **有效設定(Phase 5 resolution)是比對基準,不是宣告層。** `resolution_source == "unavailable"` ⇒ 無法判 matched ⇒ `blocked`/`review_required`。
- **identity 用 Phase 5 的 `identity.py`**(`compatible + parent_bus + reg`),Phase 6 `matchers.py` 直接重用,兩邊不漂移。
- **plan 的 actionability 決定天花板**:只有 `direct_change`(且 context 完整、resolution complete)才可能 `matched`。`review_required`/`blocked_until_confirmed` 的 plan item 不可升級為 matched;expected identity 為 `unknown` 時直接 `review_required`(無法比對)。
- **`remove` 是高門檻**:僅 custom-board 專屬 + baseline-only + 無其他 consumer 均確認才 remove,否則 `review_required`。缺 baseline source ⇒ 一律 `review_required`。

## 1. 模組(`src/phase6_code_audit/`)

```
schemas.py        # audit item / task builder + IDs + envelope + result 常數          [M1]
auditor.py        # orchestrator:載入輸入 -> input/scope gate -> 逐 plan item -> 組裝  [M1/M5]
matchers.py       # EffectiveIndex(重用 identity)+ expected↔observed 比對             [M2]
gap_analyzer.py   # 分類權威:README gate 順序 -> matched/add/modify/remove/review/blocked [M3]
task_generator.py # audit item -> software_tasks                                        [M4]
run_code_audit.py # CLI(README Step 6)                                                 [M1]
```

## 2. 比對邏輯(matchers + gap_analyzer)

**EffectiveIndex**(over `source_resolution_graph.effective_config.dts.nodes`):
- `by_full[identity_key]` 與 `by_compat_reg` fallback(同 Phase 5 `_link` 方向,但反查:plan expected → effective node)。
- `match(expected_identity) -> (node|None, basis)`。

**單 plan item 分類(gap_analyzer,依 gate 順序)**:
```
1. run-level input/scope 不成立            -> blocked
2. plan.actionability == blocked_until_confirmed -> blocked
3. resolution_source == unavailable        -> review_required (無有效設定可比)
4. expected identity.compatible == unknown/None -> review_required (identity 不足)
5. plan.actionability != direct_change      -> review_required (需求未確認)+ 附 observed(是否存在)
6. direct_change 且可比:
     node 不存在                            -> add
     node 存在, status okay, required props 齊 -> matched
     node 存在, 但 status!=okay 或缺 required props -> modify(附 diff)
7. software_relevance == baseline_removal_candidate:
     baseline 專屬+無 consumer 已確認        -> remove(高門檻;預設降為 review_required)
```

**property/status 比對**(DTS):expected status 預設 `okay`(add_node 意圖);observed = node.effective_status。`missing_required = [p for p in required_properties if p not in observed effective_properties]`。node 存在且 status okay 且無 missing ⇒ matched,否則 modify。

## 3. 輸出 schema

`source_code_audit_report.json` data:
```jsonc
{
  "comparison_scope": {"board_target","kernel_commit","uboot_commit","kernel_defconfig","resolution_source"},
  "summary": {"by_result": {...counts...}, "total": N},
  "matched_items":[], "add_items":[], "modify_items":[], "remove_items":[],
  "review_required_items":[], "blocked_items":[]
}
```
audit item(README §597):`audit_id, plan_id, result, comparison_scope, expected{entity_type,identity,properties}, observed{source_file,line_range,effective_properties}, match_basis[], evidence_ids[], confidence, verification[], notes[], downgrade_reasons[]`。

`software_tasks.json` data.tasks[](README §624):`task_id, plan_id, audit_id, priority, risk, result, source_targets, evidence_ids, preconditions, implementation_steps, verification_steps, rollback, status`。只對 add/modify/remove 產 task;matched/blocked/review_required 視情況產(review_required 產「confirm」型 task)。

## 4. 現況預期
目前真實 artifacts:system_plan 全 review_required/no_action(context 未知 + 證據 likely)、Phase 5 resolution `unavailable`(未 build)。所以 Phase 6 對真實輸入會產 **blocked/review_required 為主**(正確)。matched/add/modify/remove 路徑用合成 fixture(context 完整 + effective config + direct_change plan)驗證。
