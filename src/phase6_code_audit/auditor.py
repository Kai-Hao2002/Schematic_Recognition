"""Phase 6 — Source Code Audit orchestrator.

Compares the Phase 4 System Plan against the Phase 5 effective source resolution for the
board target and produces ``source_code_audit_report.json`` + ``software_tasks.json``.

Audit order (README §573-580): confirm comparison scope FIRST, then evidence, then
preconditions, then entity resolution, then semantic-identity compare, then classify.

M1 scope: input/scope gate + artifact assembly are real; per-item classification is a
placeholder (every comparable item -> review_required) until matchers (M2) + gap_analyzer
(M3) land. A failed input gate blocks the whole run (README §591).
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from phase3_knowledge.utils import relative_posix, sha256_file, stable_json_dump, utc_now

from . import gap_analyzer, schemas, task_generator
from .matchers import EffectiveIndex


class Auditor:
    def __init__(
        self,
        *,
        system_plan: dict[str, Any],
        inventory: dict[str, Any],
        resolution: dict[str, Any],
        context: dict[str, Any],
        output_dir: Path,
        project_root: Path,
        input_paths: list[Path],
    ):
        self.system_plan = system_plan or {}
        self.inventory = inventory or {}
        self.resolution = resolution or {}
        self.context = context or {}
        self.output_dir = output_dir.resolve()
        self.project_root = project_root.resolve()
        self.input_paths = input_paths
        self.generated_at = utc_now()

    # ── public entry ─────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        env = schemas.envelope(
            generated_at=self.generated_at,
            execution_context_id=self.context.get("context_id", "missing"),
            input_artifacts=self._input_artifacts(),
        )
        scope = self._comparison_scope()
        ok, blocked_reasons = self._input_gate()
        plan_items = self.system_plan.get("data", {}).get("plan_items", [])

        # no_action plan items carry no expected software change -> nothing to audit; skip
        # them (and count) instead of flooding review_required with empty-identity items.
        auditable = [i for i in plan_items if i.get("actionability") != "no_action"]
        skipped_no_action = len(plan_items) - len(auditable)

        if not ok:
            audits = [self._blocked_audit(item, scope, blocked_reasons) for item in auditable]
        else:
            index = EffectiveIndex(self.resolution, self.inventory)
            audits = [self._classify(item, scope, index) for item in auditable]
        audits.sort(key=lambda a: a["audit_id"])

        buckets = {bucket: [] for bucket in schemas.RESULT_BUCKET.values()}
        for audit in audits:
            buckets[schemas.RESULT_BUCKET[audit["result"]]].append(audit)

        by_result = Counter(a["result"] for a in audits)
        report = {
            **env,
            "artifact_type": schemas.ARTIFACT_TYPE,
            "status": schemas.STATUS_BLOCKED if not ok else schemas.STATUS_COMPLETED,
            "data": {
                "comparison_scope": scope,
                "summary": {
                    "plan_item_count": len(plan_items),
                    "auditable": len(audits),
                    "skipped_no_action": skipped_no_action,
                    "by_result": dict(sorted(by_result.items())),
                },
                "blocked_reasons": sorted(blocked_reasons),
                **buckets,
            },
        }
        tasks = {
            **env,
            "artifact_type": schemas.TASKS_ARTIFACT_TYPE,
            "status": report["status"],
            "data": {"tasks": self._build_tasks(audits, scope)},
        }
        stable_json_dump(report, self.output_dir / "source_code_audit_report.json")
        stable_json_dump(tasks, self.output_dir / "software_tasks.json")

        return {
            "status": report["status"],
            "audit_count": len(audits),
            "skipped_no_action": skipped_no_action,
            "by_result": dict(sorted(by_result.items())),
            "task_count": len(tasks["data"]["tasks"]),
            "resolution_source": scope["resolution_source"],
        }

    # ── gate + scope ─────────────────────────────────────────────────────────

    def _input_gate(self) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if self.system_plan.get("artifact_type") != "system_plan":
            reasons.append(f"unexpected system_plan artifact_type: {self.system_plan.get('artifact_type')!r}")
        if self.system_plan.get("status") == "blocked":
            reasons.append("system_plan status is blocked")
        if self.inventory.get("artifact_type") != "source_code_inventory":
            reasons.append(f"unexpected inventory artifact_type: {self.inventory.get('artifact_type')!r}")
        if self.resolution.get("artifact_type") != "source_resolution_graph":
            reasons.append(f"unexpected resolution artifact_type: {self.resolution.get('artifact_type')!r}")
        return (not reasons), reasons

    def _comparison_scope(self) -> dict[str, Any]:
        sb = self.context.get("software_baseline", {}) if isinstance(self.context, dict) else {}
        bt = self.context.get("build_targets", {}) if isinstance(self.context, dict) else {}
        res_data = self.resolution.get("data", {})
        board = res_data.get("board_target", {}).get("board_name") or self.context.get("custom_board", {}).get("id")
        return {
            "board_target": board,
            "kernel_commit": sb.get("kernel_commit"),
            "uboot_commit": sb.get("uboot_commit"),
            "kernel_defconfig": bt.get("kernel_defconfig"),
            "resolution_source": res_data.get("resolution_source", "unavailable"),
        }

    # ── per-item classification ──────────────────────────────────────────────

    def _classify(self, item: dict[str, Any], scope: dict[str, Any], index: EffectiveIndex) -> dict[str, Any]:
        expected = self._expected(item)
        verdict = gap_analyzer.classify(item, expected, index)
        return schemas.build_audit_item(
            aid=schemas.audit_id(item["plan_id"]),
            plan_id=item["plan_id"],
            result=verdict["result"],
            comparison_scope=scope,
            expected=expected,
            observed=verdict["observed"],
            match_basis=verdict["match_basis"],
            evidence_ids=item.get("evidence_ids", []),
            confidence=verdict["confidence"],
            verification=item.get("acceptance_criteria", []),
            notes=verdict["notes"],
            downgrade_reasons=verdict["downgrade_reasons"],
        )

    def _blocked_audit(self, item: dict[str, Any], scope: dict[str, Any], reasons: list[str]) -> dict[str, Any]:
        return schemas.build_audit_item(
            aid=schemas.audit_id(item["plan_id"]),
            plan_id=item["plan_id"],
            result=schemas.RESULT_BLOCKED,
            comparison_scope=scope,
            expected=self._expected(item),
            observed={},
            match_basis=[],
            evidence_ids=item.get("evidence_ids", []),
            confidence="blocked",
            verification=item.get("acceptance_criteria", []),
            downgrade_reasons=sorted(reasons),
        )

    @staticmethod
    def _expected(item: dict[str, Any]) -> dict[str, Any]:
        pc = item.get("proposed_change", {}) or {}
        identity = pc.get("identity", {}) or {}
        category = item.get("category")
        entity_type = "dts_node" if category == "device_tree" else ("uboot" if category == "bootloader" else "unknown")
        return {
            "entity_type": entity_type,
            "identity": {
                "compatible": identity.get("compatible"),
                "parent_bus": identity.get("parent_bus"),
                "reg": identity.get("reg"),
            },
            "operation": pc.get("operation"),
            "target_scope": pc.get("target_scope"),
            "required_properties": pc.get("required_properties", []),
        }

    # ── tasks (M4) ─────────────────────────────────────────────────────────────

    def _build_tasks(self, audits: list[dict[str, Any]], scope: dict[str, Any]) -> list[dict[str, Any]]:
        return task_generator.generate(audits)

    # ── provenance ───────────────────────────────────────────────────────────

    def _input_artifacts(self) -> list[dict[str, str]]:
        records = []
        for path in self.input_paths:
            if path and path.exists():
                records.append({"path": relative_posix(path, self.project_root), "sha256": sha256_file(path)})
        return sorted(records, key=lambda r: r["path"])
