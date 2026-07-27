"""Phase 4 — System Plan orchestration.

Reads the Phase 2 hardware diff + review and the Phase 3 knowledge/evidence, turns
each hardware change into an evidence-linked, gated software-plan candidate, and
writes a deterministic, traceable system_plan.json. Deterministic core is the
authority; the optional LLM layer only annotates.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from phase3_knowledge.utils import relative_posix, sha256_file, stable_json_dump, utc_now

from . import schemas, validators
from .evidence_mapper import EvidenceIndex, map_component_item, map_net_item
from .llm_assist import LLMAssistant


class SystemPlanner:
    def __init__(
        self,
        *,
        diff: dict[str, Any],
        diff_review: dict[str, Any],
        knowledge_index: dict[str, Any],
        evidence_catalog: dict[str, Any],
        context: dict[str, Any],
        output_dir: Path,
        project_root: Path,
        input_paths: list[Path],
        mode: str = "baseline-diff",
        enable_llm: bool = False,
        llm_limit: int = 40,
    ):
        self.diff = diff or {}
        self.diff_review = diff_review or {}
        self.knowledge_index = knowledge_index or {}
        self.evidence_catalog = evidence_catalog or {}
        self.context = context or {}
        self.output_dir = output_dir.resolve()
        self.project_root = project_root.resolve()
        self.input_paths = input_paths
        self.mode = mode
        self.enable_llm = enable_llm
        self.llm_limit = llm_limit
        self._llm_budget = llm_limit
        self.generated_at = utc_now()

    # ── public entry ─────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        env = schemas.envelope(
            generated_at=self.generated_at,
            execution_context_id=self.context.get("context_id", "missing"),
            input_artifacts=self._input_artifacts(),
        )

        ok, blocked_reasons = validators.input_gate(self.diff, self.diff_review, self.knowledge_index)
        if not ok:
            return self._emit_blocked(env, blocked_reasons)

        evidence = self.evidence_catalog.get("data", {}).get("evidence", [])
        index = EvidenceIndex(evidence)
        evidence_ids_present = {e["evidence_id"] for e in evidence}
        assistant = LLMAssistant() if self.enable_llm else None

        # When the LLM budget is limited, spend it on the highest-priority nets first.
        review_queue = list(self.diff_review.get("review_queue", []))
        if assistant is not None:
            review_queue.sort(key=lambda r: (r.get("priority", "P9"), r.get("normalized_name", "")))

        items: list[dict[str, Any]] = []
        for review_item in review_queue:
            items.append(self._plan_from_candidate(map_net_item(review_item, index), index, assistant))
        for comp in self.diff.get("component_differences", []):
            items.append(self._plan_from_candidate(map_component_item(comp, index), index, assistant))

        items.sort(key=lambda it: it["plan_id"])
        validation = validators.validate_plan(items, evidence_ids_present)

        llm_warnings = assistant.warnings if assistant else []
        summary = self._summary(items, validation, llm_warnings)

        plan = {
            **env,
            "artifact_type": schemas.ARTIFACT_TYPE,
            "status": "completed",
            "mode": self.mode,
            "data": {"summary": summary, "plan_items": items},
        }
        report = {
            **env,
            "artifact_type": schemas.VALIDATION_ARTIFACT_TYPE,
            "data": {**validation, "llm_warnings": sorted(llm_warnings)},
        }
        stable_json_dump(plan, self.output_dir / "system_plan.json")
        stable_json_dump(report, self.output_dir / "system_plan_validation_report.json")
        return {"status": "completed", **summary, "validation_status": validation["status"]}

    # ── helpers ──────────────────────────────────────────────────────────────

    def _plan_from_candidate(self, candidate: dict[str, Any], index: EvidenceIndex, assistant: LLMAssistant | None) -> dict[str, Any]:
        decision = validators.gate(candidate, self.context)

        llm_assist: dict[str, Any] | None = None
        if assistant is not None and assistant.enabled and self._llm_budget > 0 and candidate["software_relevance"] != "no_software_action":
            self._llm_budget -= 1
            texts = self._evidence_texts(candidate["evidence_ids"], index)
            llm_assist = assistant.assist(candidate, texts)

        group = candidate["interface_group"] if candidate["kind"] == "net" else "comp"
        pid = schemas.plan_id(group, f"{candidate['kind']}-{candidate['key']}-{candidate['diff_status']}")

        return schemas.build_plan_item(
            pid=pid,
            status=decision["status"],
            category=candidate["plan_category"],
            hardware_change_ids=candidate["hardware_change_ids"],
            software_relevance=candidate["software_relevance"],
            inference_basis=candidate["inference_basis"],
            proposed_change=candidate["proposed_change"],
            preconditions=decision["preconditions"],
            evidence_ids=candidate["evidence_ids"],
            evidence_strength=decision["evidence_strength"],
            actionability=decision["actionability"],
            acceptance_criteria=candidate["acceptance_criteria"],
            downgrade_reasons=decision["downgrade_reasons"],
            source_evidence=candidate["source_evidence"],
            llm_assist=llm_assist,
        )

    @staticmethod
    def _evidence_texts(evidence_ids: list[str], index: EvidenceIndex) -> list[str]:
        texts: list[str] = []
        for eid in evidence_ids:
            item = index._by_id.get(eid)  # noqa: SLF001 - internal read for prompt context
            if item:
                texts.append(f"{item.get('source_path', '')}: {item.get('claim', '')}")
        return texts

    def _input_artifacts(self) -> list[dict[str, str]]:
        records = []
        for path in self.input_paths:
            if path and path.exists():
                records.append({"path": relative_posix(path, self.project_root), "sha256": sha256_file(path)})
        return sorted(records, key=lambda r: r["path"])

    def _emit_blocked(self, env: dict[str, Any], reasons: list[str]) -> dict[str, Any]:
        plan = {
            **env,
            "artifact_type": schemas.ARTIFACT_TYPE,
            "status": "blocked",
            "mode": self.mode,
            "data": {"summary": {"status": "blocked", "plan_item_count": 0}, "blocked_reasons": sorted(reasons), "plan_items": []},
        }
        stable_json_dump(plan, self.output_dir / "system_plan.json")
        report = {**env, "artifact_type": schemas.VALIDATION_ARTIFACT_TYPE, "data": {"status": "blocked", "errors": sorted(reasons), "warnings": []}}
        stable_json_dump(report, self.output_dir / "system_plan_validation_report.json")
        return {"status": "blocked", "blocked_reasons": sorted(reasons)}

    @staticmethod
    def _summary(items: list[dict[str, Any]], validation: dict[str, Any], llm_warnings: list[str]) -> dict[str, Any]:
        by_relevance = Counter(i["software_relevance"] for i in items)
        by_actionability = Counter(i["actionability"] for i in items)
        by_status = Counter(i["status"] for i in items)
        by_strength = Counter(i["evidence_strength"] for i in items)
        by_interface = Counter(i["source_evidence"].get("category", "") if i["source_evidence"].get("type") == "net_review" else "component" for i in items)
        actionable = sum(1 for i in items if i["actionability"] != "no_action")
        with_evidence = sum(1 for i in items if i["evidence_ids"])
        with_llm = sum(1 for i in items if i.get("llm_assist"))
        return {
            "plan_item_count": len(items),
            "net_items": sum(1 for i in items if i["source_evidence"].get("type") == "net_review"),
            "component_items": sum(1 for i in items if i["source_evidence"].get("type") == "component_diff"),
            "actionable_items": actionable,
            "no_software_action_items": by_relevance.get("no_software_action", 0),
            "items_with_linked_evidence": with_evidence,
            "items_with_llm_assist": with_llm,
            "by_software_relevance": dict(sorted(by_relevance.items())),
            "by_actionability": dict(sorted(by_actionability.items())),
            "by_status": dict(sorted(by_status.items())),
            "by_evidence_strength": dict(sorted(by_strength.items())),
            "by_review_category": dict(sorted(by_interface.items())),
            "validation_errors": len(validation.get("errors", [])),
            "llm_warning_count": len(llm_warnings),
        }
