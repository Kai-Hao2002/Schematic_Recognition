"""Phase 6 — semantic-identity matching: System Plan expected  ↔  Phase 5 effective source.

Reuses phase5 ``identity.py`` so the match key (``compatible + parent_bus + reg``) is
identical on both sides. Given a plan item's expected identity, ``EffectiveIndex.match``
finds the effective DTS node it refers to:

  1. exact ``compatible + parent_bus + reg``
  2. ``compatible + reg`` fallback — the usual hit from a plan, whose ``parent_bus`` is
     ``"unknown"`` until confirmed evidence lands (and the path Phase 5 uses for
     ``&label``-override-added nodes)
  3. ``compatible`` only ⇒ ambiguous, NOT a confident match (returns candidates, no node)

``build_observed`` assembles the observed side gap_analyzer (P6-M3) needs: effective
status, which required properties are missing, and the source ``file:line`` recovered from
the effective node's declaration ``provenance_links`` (the effective .dtb itself has no
file/line — only the declaration layer does).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from phase5_source_scan import identity

# match basis / no-match reason tags.
BASIS_FULL = "compatible+parent_bus+reg"
BASIS_COMPAT_REG = "compatible+reg"
BASIS_COMPAT_ONLY = "compatible_only_ambiguous"
NO_IDENTITY = "no_identity"
NOT_FOUND = "not_found"


def _prop_present(name: str, props: dict[str, Any]) -> bool:
    """Is a required property (plan uses generic names) present among the effective
    property keys (actual DT property names)?"""
    keys = props.keys()
    if name == "interrupts":
        return "interrupts" in props or "interrupts-extended" in props
    if name == "supply":
        return any(k.endswith("-supply") for k in keys)
    if name == "pinctrl":
        return any(k.startswith("pinctrl-") for k in keys)
    if name == "gpios":
        return any(k == "gpios" or k.endswith("-gpios") for k in keys)
    if name == "clocks":
        return "clocks" in props
    return name in props


class EffectiveIndex:
    """Index over the Phase 5 effective DTS nodes, plus a declaration node_id -> file:line
    map (from the inventory) so observations can cite source locations."""

    def __init__(self, resolution: dict[str, Any], inventory: dict[str, Any] | None = None):
        data = resolution.get("data", {}) if isinstance(resolution, dict) else {}
        self.resolution_source = data.get("resolution_source", "unavailable")
        self.nodes = data.get("effective_config", {}).get("dts", {}).get("nodes", [])

        self._by_full: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
        self._by_compat_reg: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
        for node in self.nodes:
            ident = node.get("identity", {}) or {}
            self._by_full[identity.identity_key(ident)].append(node)
            self._by_compat_reg[(ident.get("compatible") or "", str(ident.get("reg") or ""))].append(node)

        self._decl_loc: dict[str, dict[str, Any]] = {}
        decl = (inventory or {}).get("data", {}).get("declaration_layer", {})
        for node in decl.get("dts_nodes", []):
            self._decl_loc[node["node_id"]] = node.get("defined_in", {})
        for node in decl.get("uboot", {}).get("dts_nodes", []):
            self._decl_loc[node["node_id"]] = node.get("defined_in", {})

    def available(self) -> bool:
        """False when there is no effective config to compare against (no build artifact)."""
        return self.resolution_source != "unavailable"

    def match(self, expected_identity: dict[str, Any]) -> tuple[dict[str, Any] | None, str, list[dict[str, Any]]]:
        """Return (node | None, basis_or_reason, candidates)."""
        compat = expected_identity.get("compatible")
        if not compat or compat == "unknown":
            return None, NO_IDENTITY, []
        reg = identity.normalize_reg(expected_identity.get("reg"))
        parent = expected_identity.get("parent_bus")

        if parent and parent != "unknown":
            full = self._by_full.get(identity.identity_key({"compatible": compat, "parent_bus": parent, "reg": reg}))
            if full:
                return full[0], BASIS_FULL, full

        partial = self._by_compat_reg.get((compat, str(reg or "")))
        if partial:
            return partial[0], BASIS_COMPAT_REG, partial

        compat_only = [n for n in self.nodes if compat in (n.get("compatible") or [])]
        if compat_only:
            return None, BASIS_COMPAT_ONLY, compat_only
        return None, NOT_FOUND, []

    def build_observed(self, node: dict[str, Any] | None, required_properties: list[str]) -> dict[str, Any]:
        """Observed side for an audit item. ``{}`` when no node matched."""
        if node is None:
            return {}
        props = node.get("effective_properties", {}) or {}
        source_file, line_range = self._source_location(node.get("provenance_links", []))
        return {
            "path": node.get("path"),
            "compatible": node.get("compatible"),
            "reg": node.get("reg"),
            "effective_status": node.get("effective_status"),
            "effective_properties": props,
            "missing_required": [p for p in required_properties if not _prop_present(p, props)],
            "source_file": source_file,
            "line_range": line_range,
            "source_linked": node.get("source_linked", False),
            "provenance_links": node.get("provenance_links", []),
            "driver_binding_candidate": node.get("driver_binding_candidate"),
        }

    def _source_location(self, provenance_links: list[dict[str, Any]]) -> tuple[str | None, list[int] | None]:
        for link in provenance_links:
            loc = self._decl_loc.get(link.get("node_id"))
            if loc:
                return loc.get("file"), [loc.get("line_start"), loc.get("line_end")]
        return None, None
