"""Phase 7 — engineering report writer.

Consolidates every upstream artifact (Phase 2 hardware diff + review, Phase 3 knowledge
validation, Phase 4 system plan, Phase 5 source inventory/resolution, Phase 6 audit +
tasks) into a single, traceable ``engineering_report.json`` (machine) and, from M2,
``engineering_report.md`` (human). It does NOT re-derive any conclusion: it rolls up the
deterministic summaries each phase already produced and links them by id
(hardware_change -> plan_id -> audit_id -> task_id).

The report is ALWAYS produced. When an upstream artifact is missing or blocked, the
relevant section is marked ``available: false`` with a reason and the overall ``readiness``
reflects it — an honest picture, never a crash (mirrors the graceful-degrade pattern used
across the pipeline).
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from phase3_knowledge.utils import relative_posix, sha256_file, stable_json_dump, utc_now

from . import markdown, schemas

# How many end-to-end traceability chains to sample into the report (bounded, not silent —
# the total count is reported alongside the sample).
_TRACE_SAMPLE = 25


class ReportWriter:
    def __init__(
        self,
        *,
        diff: dict[str, Any] | None = None,
        diff_review: dict[str, Any] | None = None,
        knowledge_validation: dict[str, Any] | None = None,
        system_plan: dict[str, Any] | None = None,
        inventory: dict[str, Any] | None = None,
        resolution: dict[str, Any] | None = None,
        audit: dict[str, Any] | None = None,
        tasks: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        output_dir: Path,
        project_root: Path,
        input_paths: list[Path],
        narrative: str | None = None,
        narrator: Any = None,
    ):
        self.diff = diff or {}
        self.diff_review = diff_review or {}
        self.knowledge_validation = knowledge_validation or {}
        self.system_plan = system_plan or {}
        self.inventory = inventory or {}
        self.resolution = resolution or {}
        self.audit = audit or {}
        self.tasks = tasks or {}
        self.context = context or {}
        self.output_dir = output_dir.resolve()
        self.project_root = project_root.resolve()
        self.input_paths = input_paths
        self.narrative = narrative
        self.narrator = narrator
        self.generated_at = utc_now()
        self._report: dict[str, Any] | None = None

    # ── public entry ─────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        report = self.build()
        json_path = self.output_dir / "engineering_report.json"
        md_path = self.output_dir / "engineering_report.md"
        stable_json_dump(report, json_path)
        md_path.write_text(markdown.render(report), encoding="utf-8")
        return {
            "status": report["status"],
            "readiness": report["data"]["readiness"],
            "task_count": report["data"]["tasks"]["total"],
            "blocker_count": len(report["data"]["blockers"]),
            "report_json": relative_posix(json_path, self.project_root),
            "report_md": relative_posix(md_path, self.project_root),
        }

    def build(self) -> dict[str, Any]:
        if self._report is not None:  # memoized: avoid a second LLM call from the Jira path
            return self._report
        env = schemas.envelope(
            generated_at=self.generated_at,
            execution_context_id=self.context.get("context_id", "missing"),
            input_artifacts=self._input_artifacts(),
        )
        audit_section = self._audit_section()
        tasks_section = self._tasks_section()
        readiness = self._readiness(audit_section)
        data = {
            "readiness": readiness,
            "pipeline": self._pipeline_status(),
            "hardware": self._hardware_section(),
            "knowledge": self._knowledge_section(),
            "system_plan": self._system_plan_section(),
            "source": self._source_section(),
            "audit": audit_section,
            "tasks": tasks_section,
            "blockers": self._blockers(audit_section, tasks_section),
            "traceability": self._traceability(),
            "narrative": self.narrative or self._default_narrative(readiness, audit_section, tasks_section),
        }
        # Optional advisory: let the LLM rewrite only the prose, never the numbers above.
        if self.narrator is not None and not self.narrative:
            llm_text = self.narrator.summarize(data)
            if llm_text:
                data["narrative"] = llm_text
                data["narrative_source"] = "llm_advisory"
        self._report = {
            **env,
            "artifact_type": schemas.ARTIFACT_TYPE,
            "status": schemas.STATUS_COMPLETED,
            "data": data,
        }
        return self._report

    # ── per-phase roll-ups ─────────────────────────────────────────────────────

    def _pipeline_status(self) -> list[dict[str, Any]]:
        """One row per upstream phase: is its artifact present, and what state is it in."""
        rows = [
            ("phase2_diff", "hardware_diff_report", self.diff, self.diff.get("status")),
            ("phase2_diff_review", "hardware_diff_review", self.diff_review, self.diff_review.get("status")),
            ("phase3_knowledge", "knowledge_validation_report", self.knowledge_validation,
             self.knowledge_validation.get("data", {}).get("status")),
            ("phase4_system_plan", "system_plan", self.system_plan, self.system_plan.get("status")),
            ("phase5_inventory", "source_code_inventory", self.inventory, self.inventory.get("status")),
            ("phase5_resolution", "source_resolution_graph", self.resolution, self.resolution.get("status")),
            ("phase6_audit", "source_code_audit_report", self.audit, self.audit.get("status")),
            ("phase6_tasks", "software_tasks", self.tasks, self.tasks.get("status")),
        ]
        out = []
        for phase, artifact, obj, status in rows:
            available = bool(obj)
            out.append({
                "phase": phase,
                "artifact": artifact,
                "available": available,
                "status": status if available else None,
                "note": None if available else "artifact not produced yet",
            })
        return out

    def _hardware_section(self) -> dict[str, Any]:
        if not self.diff:
            return {"available": False, "reason": "hardware diff report not provided"}
        summary = self.diff.get("summary", {}) or {}
        review_summary = self.diff_review.get("summary", {}) or {}
        return {
            "available": True,
            "comparability": self.diff.get("comparability", {}),
            "components": summary.get("components", {}),
            "nets": summary.get("nets", {}),
            "matched_components": summary.get("matched_components"),
            "review_queue_total": review_summary.get("review_queue"),
            "review_by_priority": review_summary.get("by_priority", {}),
            "review_by_interface_group": review_summary.get("by_interface_group", {}),
        }

    def _knowledge_section(self) -> dict[str, Any]:
        if not self.knowledge_validation:
            return {"available": False, "reason": "knowledge validation report not provided"}
        d = self.knowledge_validation.get("data", {}) or {}
        return {
            "available": True,
            "status": d.get("status"),
            "document_count": d.get("document_count"),
            "evidence_count": d.get("evidence_count"),
            "version_status_counts": d.get("version_status_counts", {}),
            "warning_count": len(d.get("warnings", []) or []),
            "error_count": len(d.get("errors", []) or []),
        }

    def _system_plan_section(self) -> dict[str, Any]:
        if not self.system_plan:
            return {"available": False, "reason": "system plan not provided"}
        s = self.system_plan.get("data", {}).get("summary", {}) or {}
        return {
            "available": True,
            "status": self.system_plan.get("status"),
            "plan_item_count": len(self.system_plan.get("data", {}).get("plan_items", [])),
            "actionable_items": s.get("actionable_items"),
            "by_actionability": s.get("by_actionability", {}),
            "by_software_relevance": s.get("by_software_relevance", {}),
            "by_evidence_strength": s.get("by_evidence_strength", {}),
        }

    def _source_section(self) -> dict[str, Any]:
        inv, res = bool(self.inventory), bool(self.resolution)
        if not inv and not res:
            return {"available": False, "reason": "no source scan artifacts (Phase 5 not run against a source tree yet)"}
        res_data = self.resolution.get("data", {}) or {}
        return {
            "available": True,
            "inventory_present": inv,
            "resolution_present": res,
            "resolution_source": res_data.get("resolution_source", "unavailable"),
            "board_target": res_data.get("board_target", {}).get("board_name"),
        }

    def _audit_section(self) -> dict[str, Any]:
        if not self.audit:
            return {"available": False, "reason": "source code audit report not provided", "by_result": {}}
        d = self.audit.get("data", {}) or {}
        summary = d.get("summary", {}) or {}
        return {
            "available": True,
            "status": self.audit.get("status"),
            "comparison_scope": d.get("comparison_scope", {}),
            "plan_item_count": summary.get("plan_item_count"),
            "auditable": summary.get("auditable"),
            "skipped_no_action": summary.get("skipped_no_action"),
            "by_result": dict(summary.get("by_result", {})),
            "resolution_source": (d.get("comparison_scope", {}) or {}).get("resolution_source", "unavailable"),
            "blocked_reasons": sorted(d.get("blocked_reasons", []) or []),
        }

    def _tasks_section(self) -> dict[str, Any]:
        items = self.tasks.get("data", {}).get("tasks", []) if self.tasks else []
        compact = [
            {
                "task_id": t.get("task_id"),
                "plan_id": t.get("plan_id"),
                "audit_id": t.get("audit_id"),
                "result": t.get("result"),
                "priority": t.get("priority"),
                "risk": t.get("risk"),
                "status": t.get("status"),
                "source_targets": t.get("source_targets", []),
                "evidence_ids": t.get("evidence_ids", []),
                "preconditions": t.get("preconditions", []),
            }
            for t in items
        ]
        return {
            "available": bool(self.tasks),
            "total": len(compact),
            "by_priority": dict(sorted(Counter(t["priority"] for t in compact).items())),
            "by_status": dict(sorted(Counter(t["status"] for t in compact).items())),
            "by_result": dict(sorted(Counter(t["result"] for t in compact).items())),
            "items": compact,
        }

    # ── cross-phase synthesis ──────────────────────────────────────────────────

    def _readiness(self, audit_section: dict[str, Any]) -> str:
        if not audit_section.get("available"):
            return schemas.READY_BLOCKED_UPSTREAM
        if self.audit.get("status") == schemas.STATUS_BLOCKED:
            return schemas.READY_BLOCKED_UPSTREAM
        if audit_section.get("resolution_source", "unavailable") == "unavailable":
            return schemas.READY_BLOCKED_UPSTREAM
        by_result = audit_section.get("by_result", {})
        if any(by_result.get(r, 0) for r in ("matched", "add", "modify", "remove")):
            return schemas.READY_ACTIONABLE
        return schemas.READY_REVIEW

    def _blockers(self, audit_section: dict[str, Any], tasks_section: dict[str, Any]) -> list[str]:
        """Consolidated, de-duplicated list of what is currently stopping the work."""
        blockers: set[str] = set()
        blockers.update(audit_section.get("blocked_reasons", []) or [])
        for t in tasks_section.get("items", []):
            blockers.update(t.get("preconditions", []) or [])
        comparability = (self.diff.get("comparability", {}) or {})
        if comparability.get("status") in ("review_required", "blocked"):
            reason = comparability.get("reason", "hardware comparability not confirmed")
            blockers.add(f"hardware comparability {comparability.get('status')}: {reason}")
        if not audit_section.get("available"):
            blockers.add("Phase 6 audit not produced (Phase 5 source scan artifacts missing)")
        return sorted(blockers)

    def _traceability(self) -> dict[str, Any]:
        """Sample hardware_change -> plan_id -> audit_id -> task_id chains (bounded)."""
        plan_items = self.system_plan.get("data", {}).get("plan_items", []) if self.system_plan else []
        audit_items: list[dict[str, Any]] = []
        for bucket in ("matched_items", "add_items", "modify_items", "remove_items",
                       "review_required_items", "blocked_items"):
            audit_items.extend(self.audit.get("data", {}).get(bucket, []) or [])
        audit_by_plan = {a.get("plan_id"): a for a in audit_items}
        task_by_plan = {t.get("plan_id"): t for t in self.tasks.get("data", {}).get("tasks", [])} if self.tasks else {}

        chains = []
        for item in plan_items:
            pid = item.get("plan_id")
            aud = audit_by_plan.get(pid)
            if aud is None:
                continue  # only chain items that reached the audit (skips no_action)
            tsk = task_by_plan.get(pid)
            chains.append({
                "hardware_change_ids": item.get("hardware_change_ids", []),
                "plan_id": pid,
                "audit_id": aud.get("audit_id"),
                "result": aud.get("result"),
                "task_id": tsk.get("task_id") if tsk else None,
            })
        chains.sort(key=lambda c: c["plan_id"] or "")
        return {"total_chained": len(chains), "sample": chains[:_TRACE_SAMPLE]}

    def _default_narrative(self, readiness: str, audit_section: dict[str, Any], tasks_section: dict[str, Any]) -> str:
        board = audit_section.get("comparison_scope", {}).get("board_target") or "the custom board"
        if readiness == schemas.READY_BLOCKED_UPSTREAM:
            return (
                f"Report generated for {board}. The source-code audit is blocked upstream: the effective "
                "source resolution (built .dtb / .config) and/or a complete execution context are not yet "
                "available, so no add/modify/remove conclusions can be confirmed. Resolve the listed "
                "blockers (WSL2 build of the target BSP + filled execution context), then re-run Phases 5-7."
            )
        n = tasks_section.get("total", 0)
        if readiness == schemas.READY_REVIEW:
            return (
                f"Report generated for {board}. The pipeline compared the system plan against the effective "
                f"source, but every item currently needs engineer review ({n} review tasks). No change is "
                "auto-applied; confirm each against the datasheet/binding before implementing."
            )
        return (
            f"Report generated for {board}. The audit produced {n} actionable software tasks "
            "(add/modify/remove). Each is traceable to a hardware change, plan item and source location; "
            "review, implement, and run the listed verification steps."
        )

    # ── provenance ───────────────────────────────────────────────────────────

    def _input_artifacts(self) -> list[dict[str, str]]:
        records = []
        for path in self.input_paths:
            if path and path.exists():
                records.append({"path": relative_posix(path, self.project_root), "sha256": sha256_file(path)})
        return sorted(records, key=lambda r: r["path"])
