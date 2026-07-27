"""Phase 4 System Plan — schema constants, deterministic IDs, and item/envelope builders.

Pure data helpers with no I/O. The planner assembles items from these so the output
JSON is deterministic and reproducible (stable IDs, stable key order).
"""
from __future__ import annotations

from typing import Any

from phase3_knowledge.utils import short_hash, slug

# ── Controlled vocabularies (README §469-481) ─────────────────────────────────

SOFTWARE_RELEVANCE = (
    "no_software_action",
    "peripheral_candidate",
    "configuration_candidate",
    "direct_change_candidate",
    "baseline_removal_candidate",
)

ACTIONABILITY = (
    "no_action",
    "direct_change",
    "review_required",
    "blocked_until_confirmed",
)

EVIDENCE_STRENGTH = (
    "confirmed",
    "likely",
    "weak",
    "connector_only",
    "inventory_only",
)

PLAN_STATUS = ("candidate", "review_required", "blocked")

# proposed_change.target_scope values understood by the (future) Phase 6 audit.
TARGET_SCOPE = ("kernel_dts", "kernel_defconfig", "uboot", "uboot_dts", "none")

SCHEMA_VERSION = "1.0"
TOOL_VERSION = "phase4-system-plan-1.0"
ARTIFACT_TYPE = "system_plan"
VALIDATION_ARTIFACT_TYPE = "system_plan_validation_report"


# ── Deterministic identifiers ─────────────────────────────────────────────────
# Phase 2 diff items carry no stable IDs, so Phase 4 mints them from natural keys
# (net normalized_name, component refdes). The short hash of the full natural key
# keeps IDs collision-free even when the readable slug is truncated.

def hardware_change_id(kind: str, key: str, status: str) -> str:
    """Stable id for a hardware diff item. kind: 'NET' or 'COMP'."""
    natural = f"{kind}:{key}:{status}"
    return f"HWDIFF-{kind.upper()}-{slug(key, 32).upper()}-{short_hash(natural, 8).upper()}"


def plan_id(group: str, key: str) -> str:
    """Stable plan id. group is the interface group / scope tag; key the natural key."""
    natural = f"{group}:{key}"
    return f"SP-{slug(group, 16).upper()}-{slug(key, 28).upper()}-{short_hash(natural, 8).upper()}"


# ── Plan item builder ─────────────────────────────────────────────────────────

def build_plan_item(
    *,
    pid: str,
    status: str,
    category: str,
    hardware_change_ids: list[str],
    software_relevance: str,
    inference_basis: list[str],
    proposed_change: dict[str, Any],
    preconditions: list[str],
    evidence_ids: list[str],
    evidence_strength: str,
    actionability: str,
    acceptance_criteria: list[str],
    downgrade_reasons: list[str] | None = None,
    source_evidence: dict[str, Any] | None = None,
    llm_assist: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a system_plan item with all README fields in a stable shape.

    `source_evidence` retains the raw hardware/back-link context (node evidence,
    priority, rationale) so every conclusion is traceable. `llm_assist`, when
    present, is advisory only and never alters status/actionability.
    """
    item: dict[str, Any] = {
        "plan_id": pid,
        "status": status,
        "category": category,
        "hardware_change_ids": sorted(set(hardware_change_ids)),
        "software_relevance": software_relevance,
        "inference_basis": inference_basis,
        "proposed_change": proposed_change,
        "preconditions": preconditions,
        "evidence_ids": sorted(set(evidence_ids)),
        "evidence_strength": evidence_strength,
        "actionability": actionability,
        "acceptance_criteria": acceptance_criteria,
        "downgrade_reasons": downgrade_reasons or [],
        "source_evidence": source_evidence or {},
    }
    if llm_assist:
        item["llm_assist"] = llm_assist
    return item


def make_proposed_change(
    *,
    operation: str,
    target_scope: str,
    identity: dict[str, Any] | None = None,
    required_properties: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "operation": operation,
        "target_scope": target_scope,
        "identity": identity or {},
        "required_properties": required_properties or [],
    }


# ── Envelope (mirrors Phase 3 knowledge_indexer envelope) ─────────────────────

def envelope(
    *,
    generated_at: str,
    execution_context_id: str,
    input_artifacts: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "tool_version": TOOL_VERSION,
        "execution_context_id": execution_context_id,
        "input_artifacts": input_artifacts,
    }
