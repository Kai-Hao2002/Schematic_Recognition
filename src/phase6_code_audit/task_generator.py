"""Phase 6 — software task generation.

Turns audit items into actionable ``software_tasks`` (README §624) for BSP / bring-up
engineers. Tasks are produced for results that imply work:

  * add / modify / remove  -> an implementation task (concrete steps from expected/observed)
  * review_required        -> a "confirm/investigate" task whose preconditions are the
                              audit's downgrade reasons (the blockers to resolve)
  * matched / blocked      -> no task (already satisfied / cannot act until inputs land)

Every task is traceable: it carries the plan_id, audit_id and evidence_ids, and its steps
cite the observed source file:line where available.
"""
from __future__ import annotations

from typing import Any

from . import schemas

_TASK_RESULTS = {schemas.RESULT_ADD, schemas.RESULT_MODIFY, schemas.RESULT_REMOVE, schemas.RESULT_REVIEW}

_PRIORITY = {schemas.RESULT_ADD: "P2", schemas.RESULT_MODIFY: "P2", schemas.RESULT_REMOVE: "P3", schemas.RESULT_REVIEW: "P2"}
_RISK = {schemas.RESULT_ADD: "medium", schemas.RESULT_MODIFY: "medium", schemas.RESULT_REMOVE: "high", schemas.RESULT_REVIEW: "low"}
_STATUS = {schemas.RESULT_ADD: "todo", schemas.RESULT_MODIFY: "todo", schemas.RESULT_REMOVE: "todo", schemas.RESULT_REVIEW: "needs_info"}

_ROLLBACK = {
    "kernel_dts": "Revert the DTS change and rebuild the dtb; confirm with `make dtbs_check`.",
    "kernel_defconfig": "Revert the defconfig change and rebuild the kernel.",
    "uboot": "Revert the U-Boot config change and rebuild U-Boot/SPL.",
    "uboot_dts": "Revert the U-Boot DTS change and rebuild U-Boot.",
}


def generate(audits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tasks = [_task(a) for a in audits if a["result"] in _TASK_RESULTS]
    tasks.sort(key=lambda t: t["task_id"])
    return tasks


def _task(audit: dict[str, Any]) -> dict[str, Any]:
    result = audit["result"]
    expected = audit.get("expected", {})
    observed = audit.get("observed", {})
    target_scope = expected.get("target_scope", "none")

    source_targets = [target_scope]
    if observed.get("source_file"):
        source_targets.append(observed["source_file"])

    return schemas.build_task(
        tid=schemas.task_id(audit["plan_id"]),
        plan_id=audit["plan_id"],
        aid=audit["audit_id"],
        result=result,
        priority=_PRIORITY.get(result, "P3"),
        risk=_RISK.get(result, "unknown"),
        source_targets=sorted(set(source_targets)),
        evidence_ids=audit.get("evidence_ids", []),
        preconditions=_preconditions(audit),
        implementation_steps=_steps(result, expected, observed, audit),
        verification_steps=audit.get("verification") or ["Build, boot the target, and confirm the expected behavior."],
        rollback=_ROLLBACK.get(target_scope, "Revert the change and rebuild the affected artifact."),
        status=_STATUS.get(result, "todo"),
    )


def _preconditions(audit: dict[str, Any]) -> list[str]:
    # For review_required the downgrade reasons ARE the blockers to resolve first.
    return list(audit.get("downgrade_reasons", []))


def _steps(result: str, expected: dict[str, Any], observed: dict[str, Any], audit: dict[str, Any]) -> list[str]:
    identity = expected.get("identity", {})
    required = expected.get("required_properties", [])
    scope = expected.get("target_scope", "the target source")

    if result == schemas.RESULT_ADD:
        steps = [f"Add a '{identity.get('compatible')}' node (reg {identity.get('reg')}) under the appropriate bus in {scope}."]
        steps.append(f"Set required properties: {', '.join(required)}." if required else "Set required properties per the applicable binding.")
        steps.append('Set status = "okay" and confirm bus/parent placement.')
        return steps

    if result == schemas.RESULT_MODIFY:
        loc = f"{observed.get('source_file')} (lines {observed.get('line_range')})"
        steps = []
        if observed.get("effective_status") and observed["effective_status"] != "okay":
            steps.append(f"In {loc}, change status from '{observed['effective_status']}' to 'okay'.")
        if observed.get("missing_required"):
            steps.append(f"In {loc}, add missing properties: {', '.join(observed['missing_required'])} (values confirmed from datasheet/binding).")
        return steps or [f"Reconcile the node at {loc} with expected identity {identity}."]

    if result == schemas.RESULT_REMOVE:
        return [
            f"Confirm the node {observed.get('path')} is custom-board specific (not a shared .dtsi/overlay/SKU option) and has no other consumers.",
            "Only if confirmed custom-only: remove the node / disable its driver enablement.",
        ]

    # review_required
    return ["Resolve the preconditions (see preconditions), then re-run the Phase 6 audit to confirm the result."]
