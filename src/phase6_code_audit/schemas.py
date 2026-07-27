"""Phase 6 — schema constants, deterministic IDs, and audit-item / task / envelope builders.

Pure data helpers, no I/O — mirrors phase4/phase5 schemas so the audit artifacts carry the
README common contract and a stable, reproducible shape.
"""
from __future__ import annotations

from typing import Any

from phase3_knowledge.utils import short_hash, slug

SCHEMA_VERSION = "1.0"
TOOL_VERSION = "phase6-code-audit-1.0"
ARTIFACT_TYPE = "source_code_audit_report"
TASKS_ARTIFACT_TYPE = "software_tasks"

# Final classification vocabulary (README §584-591).
RESULT_MATCHED = "matched"
RESULT_ADD = "add"
RESULT_MODIFY = "modify"
RESULT_REMOVE = "remove"
RESULT_REVIEW = "review_required"
RESULT_BLOCKED = "blocked"
RESULTS = (RESULT_MATCHED, RESULT_ADD, RESULT_MODIFY, RESULT_REMOVE, RESULT_REVIEW, RESULT_BLOCKED)

# report bucket key per result.
RESULT_BUCKET = {
    RESULT_MATCHED: "matched_items",
    RESULT_ADD: "add_items",
    RESULT_MODIFY: "modify_items",
    RESULT_REMOVE: "remove_items",
    RESULT_REVIEW: "review_required_items",
    RESULT_BLOCKED: "blocked_items",
}

STATUS_COMPLETED = "completed"
STATUS_BLOCKED = "blocked"


def audit_id(plan_id: str) -> str:
    """Stable audit id derived from the plan id."""
    key = plan_id[3:] if plan_id.startswith("SP-") else plan_id
    return f"AUD-{slug(key, 28).upper()}-{short_hash(plan_id, 6).upper()}"


def task_id(plan_id: str) -> str:
    key = plan_id[3:] if plan_id.startswith("SP-") else plan_id
    return f"TASK-{slug(key, 28).upper()}-{short_hash(plan_id, 6).upper()}"


def envelope(*, generated_at: str, execution_context_id: str, input_artifacts: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "tool_version": TOOL_VERSION,
        "execution_context_id": execution_context_id,
        "input_artifacts": input_artifacts,
    }


def build_audit_item(
    *,
    aid: str,
    plan_id: str,
    result: str,
    comparison_scope: dict[str, Any],
    expected: dict[str, Any],
    observed: dict[str, Any],
    match_basis: list[str],
    evidence_ids: list[str],
    confidence: str,
    verification: list[str],
    notes: list[str] | None = None,
    downgrade_reasons: list[str] | None = None,
) -> dict[str, Any]:
    """README §597 audit item shape, stable key order."""
    return {
        "audit_id": aid,
        "plan_id": plan_id,
        "result": result,
        "comparison_scope": comparison_scope,
        "expected": expected,
        "observed": observed,
        "match_basis": match_basis,
        "evidence_ids": sorted(set(evidence_ids)),
        "confidence": confidence,
        "verification": verification,
        "notes": notes or [],
        "downgrade_reasons": downgrade_reasons or [],
    }


def build_task(
    *,
    tid: str,
    plan_id: str,
    aid: str,
    result: str,
    priority: str,
    risk: str,
    source_targets: list[str],
    evidence_ids: list[str],
    preconditions: list[str],
    implementation_steps: list[str],
    verification_steps: list[str],
    rollback: str,
    status: str,
) -> dict[str, Any]:
    """README §624 software task shape."""
    return {
        "task_id": tid,
        "plan_id": plan_id,
        "audit_id": aid,
        "result": result,
        "priority": priority,
        "risk": risk,
        "source_targets": source_targets,
        "evidence_ids": sorted(set(evidence_ids)),
        "preconditions": preconditions,
        "implementation_steps": implementation_steps,
        "verification_steps": verification_steps,
        "rollback": rollback,
        "status": status,
    }
