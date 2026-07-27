"""Phase 4 — deterministic gating and plan validation. This module is the authority.

The LLM never sets actionability. `gate()` applies the README §484-492 direct_change
five-condition rule to a candidate's raw signals + the execution context, and can only
ever downgrade. `input_gate()` blocks the whole run when inputs are not comparable.
`validate_plan()` checks structural integrity of the assembled plan.
"""
from __future__ import annotations

from typing import Any

# execution_context placeholder tokens that mean "not really provided".
_PLACEHOLDERS = {"", "unknown", "required-for-audit", "required-if-uboot-in-scope", "optional", "none"}


def _is_real(value: Any) -> bool:
    return bool(value) and str(value).strip().lower() not in _PLACEHOLDERS


def execution_context_ready(context: dict[str, Any]) -> tuple[bool, list[str]]:
    """A version-dependent change may only be `direct_change` when the software
    baseline pins a concrete kernel commit (README §132-134, §583)."""
    missing: list[str] = []
    baseline = context.get("software_baseline", {}) if isinstance(context, dict) else {}
    if not _is_real(baseline.get("kernel_commit")):
        missing.append("software_baseline.kernel_commit")
    if not _is_real(baseline.get("kernel_branch")):
        missing.append("software_baseline.kernel_branch")
    build = context.get("build_targets", {}) if isinstance(context, dict) else {}
    if not _is_real(build.get("kernel_defconfig")) and not _is_real(build.get("dtb")):
        missing.append("build_targets.kernel_defconfig|dtb")
    return (not missing), missing


def input_gate(diff: dict[str, Any], diff_review: dict[str, Any], knowledge_index: dict[str, Any]) -> tuple[bool, list[str]]:
    """Return (ok, blocked_reasons). Blocks when inputs cannot be compared at all."""
    reasons: list[str] = []
    if diff.get("schema") != "hardware-graph-diff-v1":
        reasons.append(f"unexpected hw_diff schema: {diff.get('schema')!r}")
    if diff.get("status") == "blocked":
        reasons.append("hw_diff_report status is blocked")
    comparability = diff.get("comparability", {}) if isinstance(diff, dict) else {}
    if comparability.get("status") == "blocked":
        reasons.append(f"boards not comparable: {comparability.get('reason')}")
    if diff_review and diff_review.get("schema") != "hardware-graph-diff-review-v1":
        reasons.append(f"unexpected hw_diff_review schema: {diff_review.get('schema')!r}")
    if knowledge_index.get("artifact_type") not in {"knowledge_index", None}:
        reasons.append(f"unexpected knowledge_index artifact_type: {knowledge_index.get('artifact_type')!r}")
    return (not reasons), reasons


def gate(candidate: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Decide actionability/evidence_strength/status/preconditions for one candidate.

    Returns a dict merged into the plan item by the planner. Only ever downgrades:
    `direct_change` requires ALL five README conditions; any gap yields
    `review_required` (hardware/evidence gap) or `blocked_until_confirmed`
    (only the execution context is missing).
    """
    relevance = candidate["software_relevance"]
    signals = candidate["signals"]
    base_pre = list(candidate.get("preconditions", []))

    if relevance == "no_software_action":
        return {
            "status": "candidate",
            "actionability": "no_action",
            "evidence_strength": signals["base_evidence_strength"],
            "preconditions": [],
            "downgrade_reasons": [],
        }

    ctx_ready, ctx_missing = execution_context_ready(context)

    hw_reasons: list[str] = []
    # README §484-492 direct_change conditions 1-5:
    if not signals.get("topology_confirmed"):
        hw_reasons.append("topology/component identification not confirmed")
    if not signals.get("identity_confirmed"):
        hw_reasons.append("device/module identity not confirmed by applicable binding/spec evidence")
    if not signals.get("required_params_present"):
        hw_reasons.append("required parameters (reg/address/IRQ/GPIO polarity/supply/clock/boot storage) not resolved")
    if signals.get("dnp_unresolved"):
        hw_reasons.append("DNP/RFU assembly status unresolved")
    if signals.get("connector_only"):
        hw_reasons.append("connector-only difference; software-visible peripheral not established")

    ctx_reasons: list[str] = []
    if not ctx_ready:
        ctx_reasons.append("execution context incomplete: " + ", ".join(ctx_missing))

    downgrade = hw_reasons + ctx_reasons
    if not downgrade:
        actionability, status = "direct_change", "candidate"
    elif hw_reasons:
        actionability, status = "review_required", "review_required"
    else:  # only execution context missing
        actionability, status = "blocked_until_confirmed", "blocked"

    # evidence_strength never exceeds what the linked evidence supports.
    strength = signals["base_evidence_strength"]
    if actionability == "direct_change":
        strength = "confirmed"

    preconditions = base_pre + [r for r in ctx_reasons if r not in base_pre]
    return {
        "status": status,
        "actionability": actionability,
        "evidence_strength": strength,
        "preconditions": preconditions,
        "downgrade_reasons": downgrade,
    }


def validate_plan(items: list[dict[str, Any]], evidence_ids_present: set[str]) -> dict[str, Any]:
    """Structural QA over the assembled plan items."""
    errors: list[str] = []
    warnings: list[str] = []

    plan_ids = [i["plan_id"] for i in items]
    if len(plan_ids) != len(set(plan_ids)):
        errors.append("duplicate_plan_id")

    for item in items:
        pid = item["plan_id"]
        if item["software_relevance"] not in {
            "no_software_action", "peripheral_candidate", "configuration_candidate",
            "direct_change_candidate", "baseline_removal_candidate",
        }:
            errors.append(f"invalid_software_relevance:{pid}")
        if item["actionability"] not in {"no_action", "direct_change", "review_required", "blocked_until_confirmed"}:
            errors.append(f"invalid_actionability:{pid}")
        if not item.get("hardware_change_ids"):
            errors.append(f"missing_hardware_change_ids:{pid}")
        for eid in item.get("evidence_ids", []):
            if eid not in evidence_ids_present:
                errors.append(f"unresolved_evidence_id:{pid}:{eid}")
        # direct_change must be fully backed (README §490): traceable to evidence IDs.
        if item["actionability"] == "direct_change" and not item.get("evidence_ids"):
            errors.append(f"direct_change_without_evidence:{pid}")
        if item["actionability"] != "no_action" and not item.get("preconditions") and item["actionability"] != "direct_change":
            warnings.append(f"actionable_item_without_preconditions:{pid}")

    return {
        "status": "passed" if not errors else "review_required",
        "plan_item_count": len(items),
        "errors": sorted(errors),
        "warnings": sorted(warnings),
    }
