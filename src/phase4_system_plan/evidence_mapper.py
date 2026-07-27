"""Phase 4 — deterministic mapping from a hardware change to a software candidate.

Turns each Phase 2 diff / Phase 2 review item into a *candidate* dict: software
relevance, a proposed-change skeleton, linked knowledge evidence, and the raw
signals the validator uses to gate actionability. No LLM, no connectivity
inference — connectivity stays authoritative from the CAD netlist.
"""
from __future__ import annotations

from typing import Any

from . import schemas

# ── review-classifier category → base software relevance (README §469-475) ────

CATEGORY_RELEVANCE: dict[str, str] = {
    "test_point_only": "no_software_action",
    "passive_or_test_point_only": "no_software_action",
    "passive_local_net": "no_software_action",
    "unnamed_local_net": "no_software_action",
    "connector_exposure_change": "peripheral_candidate",
    "connector_interface_change": "peripheral_candidate",
    "core_endpoint_change": "configuration_candidate",
    "unmatched_core_feature": "peripheral_candidate",
    "added_removed_named_net": "configuration_candidate",
    "topology_change_review_required": "configuration_candidate",
}

CONNECTOR_CATEGORIES = {"connector_exposure_change", "connector_interface_change"}

# ── interface group → (plan category, proposed target scope) ─────────────────

INTERFACE_SCOPE: dict[str, tuple[str, str]] = {
    "usb": ("device_tree", "kernel_dts"),
    "power_pmic": ("device_tree", "kernel_dts"),
    "storage_emmc": ("device_tree", "kernel_dts"),
    "display_camera": ("device_tree", "kernel_dts"),
    "wireless_rf": ("device_tree", "kernel_dts"),
    "memory_ddr": ("bootloader", "uboot"),
    "debug_boot": ("bootloader", "uboot"),
    "other": ("device_tree", "kernel_dts"),
}

# interface group → substrings matched against evidence source_path (lowercased),
# so a candidate links to the datasheets/manuals that plausibly document it.
INTERFACE_DOC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "usb": ("usb", "reference_manual", "datasheet"),
    "power_pmic": ("pmic", "pca9452", "bq25180", "tps22965", "reference_manual"),
    "storage_emmc": ("emmc", "reference_manual", "datasheet"),
    "display_camera": ("reference_manual", "datasheet"),
    "wireless_rf": ("wifi", "wireless", "reference_manual"),
    "memory_ddr": ("ddr", "lpddr", "hardware_development", "reference_manual"),
    "debug_boot": ("u-boot", "uboot", "boot", "getting_started"),
    "other": ("reference_manual",),
}

# refdes prefixes / primitive tokens that indicate a passive with no driver surface.
_PASSIVE_PREFIXES = ("R", "C", "L", "FB", "TP", "MH", "MP")
_PASSIVE_PRIMITIVE_TOKENS = ("RES", "CAP", "IND", "CHOKE", "FERRITE", "TEST", "MOUNT")

_MAX_EVIDENCE_PER_ITEM = 8


def _refdes_prefix(refdes: str) -> str:
    letters = ""
    for ch in refdes:
        if ch.isalpha():
            letters += ch
        else:
            break
    return letters.upper()


def is_passive_refdes(refdes: str, primitive: str = "") -> bool:
    if _refdes_prefix(refdes) in _PASSIVE_PREFIXES:
        return True
    prim = (primitive or "").upper()
    return any(tok in prim for tok in _PASSIVE_PRIMITIVE_TOKENS)


class EvidenceIndex:
    """Deterministic lookup over the Phase 3 evidence catalog.

    Links are found by (a) exact net-name substring in an evidence claim/value and
    (b) interface-group keywords against the evidence source path. All evidence is
    currently `document_heading_or_label` (confidence `likely`); linking never
    upgrades that — it only makes the trail traceable.
    """

    def __init__(self, evidence: list[dict[str, Any]]):
        self._by_id: dict[str, dict[str, Any]] = {e["evidence_id"]: e for e in evidence}
        # (evidence_id, lowered searchable text) sorted by id for deterministic order.
        self._text: list[tuple[str, str]] = sorted(
            (
                (
                    e["evidence_id"],
                    f"{e.get('claim', '')}\n{e.get('value', '')}".lower(),
                )
                for e in evidence
            ),
            key=lambda pair: pair[0],
        )
        self._interface_docs: dict[str, list[str]] = {}
        for group, keywords in INTERFACE_DOC_KEYWORDS.items():
            hits = sorted(
                eid
                for eid, e in self._by_id.items()
                if any(k in e.get("source_path", "").lower() for k in keywords)
            )
            self._interface_docs[group] = hits

    def has(self, evidence_id: str) -> bool:
        return evidence_id in self._by_id

    def match_net(self, normalized_name: str, limit: int) -> list[str]:
        if not normalized_name:
            return []
        needle = normalized_name.lower()
        if len(needle) < 3:  # avoid noisy matches on very short tokens
            return []
        out = [eid for eid, text in self._text if needle in text]
        return out[:limit]

    def match_interface(self, interface_group: str, limit: int) -> list[str]:
        return self._interface_docs.get(interface_group, [])[:limit]


def _link_evidence(index: EvidenceIndex, normalized_name: str, interface_group: str) -> list[str]:
    linked = index.match_net(normalized_name, _MAX_EVIDENCE_PER_ITEM)
    if len(linked) < _MAX_EVIDENCE_PER_ITEM:
        for eid in index.match_interface(interface_group, _MAX_EVIDENCE_PER_ITEM):
            if eid not in linked:
                linked.append(eid)
            if len(linked) >= _MAX_EVIDENCE_PER_ITEM:
                break
    return sorted(set(linked))


def _base_evidence_strength(software_relevance: str, connector: bool, inventory: bool, linked: list[str]) -> str:
    if software_relevance == "no_software_action":
        return "inventory_only" if inventory else "weak"
    if connector:
        return "connector_only"
    if inventory:
        return "inventory_only"
    return "likely" if linked else "weak"


# ── net candidates (driven by the Phase 2 review queue) ──────────────────────

def map_net_item(review_item: dict[str, Any], index: EvidenceIndex) -> dict[str, Any]:
    name = review_item.get("normalized_name", "")
    category = review_item.get("category", "")
    diff_status = review_item.get("diff_status", "")
    interface_group = review_item.get("interface_group", "other")
    priority = review_item.get("priority", "")
    rationale = review_item.get("rationale", "")

    relevance = CATEGORY_RELEVANCE.get(category, "peripheral_candidate")
    connector = category in CONNECTOR_CATEGORIES
    # A named functional net that exists only in baseline is a removal candidate.
    if diff_status == "removed" and relevance in {"peripheral_candidate", "configuration_candidate"}:
        relevance = "baseline_removal_candidate"

    plan_category, target_scope = INTERFACE_SCOPE.get(interface_group, ("device_tree", "kernel_dts"))
    linked = _link_evidence(index, name, interface_group)

    hcid = schemas.hardware_change_id("NET", name or "unnamed", diff_status)

    inference_basis = [
        f"net '{name}' classified {category} / {interface_group} at priority {priority}",
    ]
    if rationale:
        inference_basis.append(f"review rationale: {rationale}")

    if relevance == "no_software_action":
        operation = "none"
        proposed = schemas.make_proposed_change(operation="none", target_scope="none")
        preconditions: list[str] = []
        acceptance: list[str] = []
    else:
        operation = {"added": "add_node", "removed": "remove_node", "modified": "modify_node"}.get(diff_status, "review_node")
        proposed = schemas.make_proposed_change(
            operation=operation,
            target_scope=target_scope,
            identity={"net": name, "interface_group": interface_group, "compatible": "unknown", "parent_bus": "unknown"},
            required_properties=["reg", "interrupts", "supply", "pinctrl"] if plan_category == "device_tree" else [],
        )
        preconditions = _net_preconditions(interface_group, connector)
        acceptance = _acceptance(interface_group, plan_category)

    signals = {
        "topology_confirmed": True,  # connectivity comes from authoritative CAD netlist
        "identity_confirmed": False,  # no binding/datasheet-structured evidence yet
        "required_params_present": False,  # reg/irq/gpio-polarity/supply not resolved
        "dnp_unresolved": False,
        "connector_only": connector,
        "inventory_only": False,
        "base_evidence_strength": _base_evidence_strength(relevance, connector, False, linked),
    }

    return {
        "kind": "net",
        "key": name,
        "diff_status": diff_status,
        "interface_group": interface_group,
        "priority": priority,
        "software_relevance": relevance,
        "plan_category": plan_category if relevance != "no_software_action" else "none",
        "proposed_change": proposed,
        "inference_basis": inference_basis,
        "evidence_ids": linked,
        "hardware_change_ids": [hcid],
        "preconditions": preconditions,
        "acceptance_criteria": acceptance,
        "signals": signals,
        "source_evidence": {
            "type": "net_review",
            "normalized_name": name,
            "category": category,
            "priority": priority,
            "diff_status": diff_status,
            "added_node_count": len(review_item.get("added_nodes", [])),
            "removed_node_count": len(review_item.get("removed_nodes", [])),
            "rationale": rationale,
        },
    }


def _net_preconditions(interface_group: str, connector: bool) -> list[str]:
    base = ["Confirm device/module identity and datasheet applicability for the execution context"]
    if connector:
        base.append("Confirm whether the connector exposes a software-visible peripheral or is mechanical/test only")
    per_group = {
        "usb": ["Confirm USB role (host/device/dual) and PHY/TCPC configuration"],
        "power_pmic": ["Confirm regulator rail, voltage, and consumer mapping", "Confirm PMIC power sequence"],
        "storage_emmc": ["Confirm eMMC/SD bus width, speed mode, and voltage"],
        "wireless_rf": ["Confirm host interface (SDIO/PCIe), reset/wake GPIO polarity, and power-on sequence"],
        "memory_ddr": ["Confirm DDR is handled by DCD/bootloader rather than DTS"],
        "debug_boot": ["Confirm boot strap intent and effect on defconfig/board config"],
        "display_camera": ["Confirm display/camera interface, lanes, and supply"],
    }
    return base + per_group.get(interface_group, [])


def _acceptance(interface_group: str, plan_category: str) -> list[str]:
    if plan_category == "device_tree":
        return ["make dtbs_check passes", "device probes in boot log", "bus communication observed"]
    if plan_category == "bootloader":
        return ["u-boot builds", "target boots", "storage/DDR init observed in boot log"]
    return ["change builds", "behavior observed on target"]


# ── component candidates (driven by hw_diff_report component_differences) ─────

def map_component_item(comp: dict[str, Any], index: EvidenceIndex) -> dict[str, Any]:
    status = comp.get("status", "")
    baseline_refdes = comp.get("baseline_refdes")
    custom_refdes = comp.get("custom_refdes")
    refdes = custom_refdes or baseline_refdes or "unknown"
    changed = comp.get("changed_metadata", {}) or {}
    primitive = ""
    for side in ("custom", "baseline"):
        primitive = primitive or (changed.get("primitive", {}) or {}).get(side, "") or ""

    passive = is_passive_refdes(refdes, primitive)
    is_ic = _refdes_prefix(refdes) in {"U", "Q"}
    dnp_unresolved = _has_dnp(changed)

    if passive:
        relevance = "no_software_action"
    elif status == "removed":
        relevance = "baseline_removal_candidate"
    elif status == "added":
        relevance = "peripheral_candidate"
    else:  # modified
        relevance = "configuration_candidate" if is_ic else "no_software_action"

    interface_group = "other"
    plan_category, target_scope = ("device_tree", "kernel_dts")
    linked = _link_evidence(index, "", interface_group) if relevance != "no_software_action" else []

    hcid = schemas.hardware_change_id("COMP", refdes, status)

    inference_basis = [f"component {refdes} diff status '{status}'"]
    if baseline_refdes and custom_refdes and baseline_refdes != custom_refdes:
        inference_basis.append(f"renumbering pair {baseline_refdes} -> {custom_refdes}")
    if changed:
        inference_basis.append("metadata changed: " + ", ".join(sorted(changed.keys())))

    if relevance == "no_software_action":
        proposed = schemas.make_proposed_change(operation="none", target_scope="none")
        preconditions: list[str] = []
        acceptance: list[str] = []
    else:
        operation = {"added": "add_node", "removed": "remove_node", "modified": "modify_node"}.get(status, "review_node")
        proposed = schemas.make_proposed_change(
            operation=operation,
            target_scope=target_scope,
            identity={"refdes": refdes, "compatible": "unknown", "parent_bus": "unknown"},
            required_properties=["reg", "interrupts", "supply"],
        )
        preconditions = ["Confirm device identity and datasheet applicability for the execution context"]
        if dnp_unresolved:
            preconditions.append("Confirm final BOM/assembly (DNP) status")
        if relevance == "baseline_removal_candidate":
            preconditions.append("Confirm the source is custom-board specific and not a shared .dtsi/overlay/SKU option (Phase 6)")
        acceptance = ["make dtbs_check passes", "device probes in boot log"]

    signals = {
        "topology_confirmed": True,
        "identity_confirmed": False,
        "required_params_present": False,
        "dnp_unresolved": dnp_unresolved,
        "connector_only": False,
        "inventory_only": passive or status in {"added", "removed"},
        "base_evidence_strength": _base_evidence_strength(relevance, False, passive or status in {"added", "removed"}, linked),
    }

    return {
        "kind": "component",
        "key": refdes,
        "diff_status": status,
        "interface_group": interface_group,
        "priority": "",
        "software_relevance": relevance,
        "plan_category": plan_category if relevance != "no_software_action" else "none",
        "proposed_change": proposed,
        "inference_basis": inference_basis,
        "evidence_ids": linked,
        "hardware_change_ids": [hcid],
        "preconditions": preconditions,
        "acceptance_criteria": acceptance,
        "signals": signals,
        "source_evidence": {
            "type": "component_diff",
            "baseline_refdes": baseline_refdes,
            "custom_refdes": custom_refdes,
            "status": status,
            "changed_metadata": changed,
        },
    }


def _has_dnp(changed_metadata: dict[str, Any]) -> bool:
    value = (changed_metadata.get("value", {}) or {})
    for side in ("baseline", "custom"):
        text = str(value.get(side) or "").upper()
        if any(tok in text for tok in ("DNP", "DNI", "DNS", "RFU")):
            return True
    return False
