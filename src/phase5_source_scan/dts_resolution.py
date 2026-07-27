"""Phase 5 — DTS effective-config resolution (build artifact = ground truth).

Runs ``dtc -I dtb -O dts`` on a built ``.dtb`` to obtain the fully-resolved device tree
(all includes expanded, all ``&label`` overrides applied, overlays merged, phandles
resolved) and extracts each node's *effective* status/properties/identity. This is the
Phase 5 core decision (docs/phase5_design.md §0): we let the kernel build do the hard
merge instead of re-implementing cpp + dtc + overlay semantics in Python.

Effective nodes are linked back to the declaration layer by semantic identity
(``compatible + parent_bus + reg``, with a ``compatible + reg`` fallback for nodes added
via ``&label`` overrides whose declaration-time parent path is only an anchor).

Degrades gracefully: no ``.dtb`` or no ``dtc`` binary => ``resolution_source:"unavailable"``
and every conclusion is ``incomplete_resolution`` (README §559-560 => Phase 6 review_required).
``resolve_from_text`` is the pure parse+link seam so the logic is testable on synthetic
decompiled-DTS text without a real ``dtc``.
"""
from __future__ import annotations

import re
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import identity
from .dts_declaration import _blank_comments  # shared, string-aware comment blanker

_STRINGS = re.compile(r'"([^"]*)"')
_HEADER = re.compile(r"^(?:([A-Za-z_][\w-]*)\s*:\s*)?(.*)$")
_DECOMPILE_TIMEOUT = 120

RESOLUTION_COMPLETE = "complete"
RESOLUTION_INCOMPLETE = "incomplete"


# ── dtc invocation ───────────────────────────────────────────────────────────

def decompile_dtb(dtb_path: Path) -> tuple[str | None, list[str]]:
    """Return (decompiled dts text, warnings). (None, [...]) if dtc is missing/failed."""
    try:
        proc = subprocess.run(
            ["dtc", "-I", "dtb", "-O", "dts", "-o", "-", str(dtb_path)],
            capture_output=True, text=True, timeout=_DECOMPILE_TIMEOUT,
        )
    except (FileNotFoundError, OSError) as exc:
        return None, [f"dtc_unavailable: {exc.__class__.__name__}"]
    except subprocess.TimeoutExpired:
        return None, ["dtc_timeout"]
    if proc.returncode != 0:
        return None, [f"dtc_failed: {(proc.stderr or '').strip()[:200]}"]
    warnings = [f"dtc_stderr: {(proc.stderr or '').strip()[:200]}"] if (proc.stderr or "").strip() else []
    return proc.stdout, warnings


# ── effective tree parse (decompiled dts is already fully resolved) ─────────────

def _first_string(value: Any) -> str | None:
    if isinstance(value, str):
        found = _STRINGS.findall(value)
        return found[0] if found else value.strip()
    return None


def _finalize(frame: dict[str, Any], line_end: int) -> dict[str, Any]:
    props = frame["props"]
    raw_status = props.get("status")
    # DT convention: an absent status means the node is effectively enabled.
    effective_status = _first_string(raw_status) if isinstance(raw_status, str) else "okay"
    compatible = _STRINGS.findall(props["compatible"]) if isinstance(props.get("compatible"), str) else []
    reg_raw = props.get("reg")
    reg_clean = reg_raw.strip().strip("<>").strip() if isinstance(reg_raw, str) else None
    # reg=None -> identity uses the (canonical) unit address, which matches across layers.
    node_ident = identity.node_identity(compatible, frame["path"], reg=None)
    return {
        "path": frame["path"],
        "label": frame["label"],
        "identity": node_ident,
        "effective_status": effective_status,
        "compatible": compatible,
        "reg": reg_clean,
        "effective_properties": props,
        "driver_binding_candidate": None,
        "provenance_links": [],
        "source_linked": False,
        "resolution": RESOLUTION_COMPLETE,
    }


def parse_effective_dts(dts_text: str, *, source: str = "<text>") -> dict[str, Any]:
    """Parse a fully-resolved (decompiled) DTS into effective nodes + aliases + chosen."""
    cleaned = _blank_comments(dts_text)
    nodes: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []

    def line_at(idx: int) -> int:
        return cleaned.count("\n", 0, idx) + 1

    i, n, buf, in_str = 0, len(cleaned), 0, False
    while i < n:
        c = cleaned[i]
        if c == '"' and (i == 0 or cleaned[i - 1] != "\\"):
            in_str = not in_str; i += 1; continue
        if in_str:
            i += 1; continue
        if c == "{":
            header = cleaned[buf:i].strip()
            m = _HEADER.match(header)
            label = m.group(1) if m else None
            name = (m.group(2) if m else header).strip()
            if not stack:
                path = "/" if name in ("", "/") else "/" + name
            else:
                path = identity.normalize_path(stack[-1]["path"].rstrip("/") + "/" + name)
            stack.append({"name": name, "label": label, "path": path, "line_start": line_at(i), "props": {}})
            buf = i + 1
        elif c == "}":
            if stack:
                nodes.append(_finalize(stack.pop(), line_at(i)))
            buf = i + 1
        elif c == ";":
            seg = cleaned[buf:i].strip()
            if seg and stack:
                if "=" in seg:
                    key, value = seg.split("=", 1)
                    stack[-1]["props"][key.strip()] = value.strip()
                else:
                    stack[-1]["props"][seg] = True
            buf = i + 1
        i += 1

    aliases: dict[str, Any] = {}
    chosen: dict[str, Any] = {}
    for node in nodes:
        if node["path"] == "/aliases":
            aliases = node["effective_properties"]
        elif node["path"] == "/chosen":
            chosen = node["effective_properties"]
    nodes.sort(key=lambda nd: nd["path"])
    return {"nodes": nodes, "aliases": aliases, "chosen": chosen, "source": source}


# ── link effective -> declaration + driver binding ──────────────────────────────

def _link(effective_nodes: list[dict[str, Any]], declaration_nodes: list[dict[str, Any]]) -> None:
    by_full: dict[tuple, list[str]] = defaultdict(list)
    by_compat_reg: dict[tuple, list[str]] = defaultdict(list)
    for dn in declaration_nodes:
        ident = identity.node_identity(dn.get("compatible"), dn.get("path", ""), dn.get("reg"))
        by_full[identity.identity_key(ident)].append(dn["node_id"])
        by_compat_reg[(ident["compatible"] or "", str(ident["reg"] or ""))].append(dn["node_id"])
    for en in effective_nodes:
        key = identity.identity_key(en["identity"])
        if by_full.get(key):
            basis = "compatible+parent_bus+reg"
            ids = by_full[key]
        else:
            cr = (en["identity"]["compatible"] or "", str(en["identity"]["reg"] or ""))
            ids = by_compat_reg.get(cr, []) if en["identity"]["compatible"] else []
            basis = "compatible+reg"
        en["provenance_links"] = [{"node_id": nid, "basis": basis} for nid in sorted(set(ids))]
        en["source_linked"] = bool(ids)


def _assign_drivers(effective_nodes: list[dict[str, Any]], driver_index: dict[str, Any] | None) -> None:
    if not driver_index:
        return
    for en in effective_nodes:
        for compat in en["compatible"]:
            if compat in driver_index:
                en["driver_binding_candidate"] = {"compatible": compat, **driver_index[compat]}
                break


# ── orchestration ────────────────────────────────────────────────────────────

def resolve_from_text(
    dts_text: str,
    declaration_nodes: list[dict[str, Any]],
    *,
    driver_index: dict[str, Any] | None = None,
    source: str = "<text>",
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Pure parse + link (test seam). Assumes ``dts_text`` is a resolved decompiled tree."""
    tree = parse_effective_dts(dts_text, source=source)
    _link(tree["nodes"], declaration_nodes)
    _assign_drivers(tree["nodes"], driver_index)
    linked = sum(1 for n in tree["nodes"] if n["source_linked"])
    return {
        "resolution_source": "dtb_decompile",
        "dts": {"nodes": tree["nodes"], "aliases": tree["aliases"], "chosen": tree["chosen"]},
        "unresolved": [],
        "warnings": warnings or [],
        "stats": {"effective_node_count": len(tree["nodes"]), "source_linked_count": linked},
    }


def resolve(
    dtb_path: Path | None,
    declaration_nodes: list[dict[str, Any]],
    *,
    driver_index: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve the effective DTS from a built ``.dtb``; degrade to ``unavailable`` otherwise."""
    if dtb_path is None or not Path(dtb_path).is_file():
        return _unavailable("no_built_dtb")
    text, warns = decompile_dtb(Path(dtb_path))
    if text is None:
        return _unavailable("dtc_unavailable_or_failed", warns)
    return resolve_from_text(text, declaration_nodes, driver_index=driver_index,
                             source=str(dtb_path), warnings=warns)


def _unavailable(reason: str, warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "resolution_source": "unavailable",
        "dts": {"nodes": [], "aliases": {}, "chosen": {}},
        "unresolved": [{"kind": "effective_dts_unavailable", "reason": reason}],
        "warnings": warnings or [],
        "stats": {"effective_node_count": 0, "source_linked_count": 0},
    }
