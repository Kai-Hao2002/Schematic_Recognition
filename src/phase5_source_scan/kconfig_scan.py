"""Phase 5 — Kconfig / defconfig scanning (declaration + effective).

Declaration layer (reuses ``phase3_knowledge.structured_parsers``):
  * ``scan_symbols``            — Kconfig symbol definitions (depends/select/imply/default) + file:line
  * ``scan_defconfig_settings`` — ``CONFIG_x=...`` lines from board defconfig(s) + file:line

Effective layer — build artifact is ground truth (README §540, and the Phase 5 design
core decision): a symbol only lands in a built ``.config`` if Kconfig already satisfied
its dependencies, so we do NOT re-implement the ``depends on`` solver. Instead:
  * ``load_effective_config``   — parse the built ``.config`` into symbol -> value
  * ``requested_vs_effective``  — did each defconfig request survive into ``.config``? (``honored``)

A dropped request (requested ``y`` but absent/other in ``.config``) is exactly the
mismatch Phase 6 audits — an unmet dependency, an override, or a stale defconfig.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from phase3_knowledge.structured_parsers import parse_defconfig, parse_kconfig
from phase3_knowledge.utils import relative_posix

_CONFIG_SET = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=(.*)$")
_CONFIG_UNSET = re.compile(r"^#\s*(CONFIG_[A-Za-z0-9_]+)\s+is not set\s*$")


def _unquote(value: Any) -> Any:
    """Strip one layer of surrounding double quotes so a defconfig ``"-wnc"`` compares
    equal to the same string in ``.config`` (they use identical syntax; only our parsers
    differ on whether quotes are kept)."""
    if isinstance(value, str) and len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


# ── discovery ────────────────────────────────────────────────────────────────

def discover_kconfig_files(root: Path, subdirs: list[str] | None = None) -> list[Path]:
    """Find ``Kconfig`` / ``Kconfig.*`` files. ``subdirs`` bounds the (potentially huge)
    tree walk to specific paths, e.g. ``["arch/arm64", "drivers/i2c"]``."""
    bases = [root / s for s in subdirs] if subdirs else [root]
    found: set[Path] = set()
    for base in bases:
        if base.is_dir():
            found.update(p for p in base.rglob("Kconfig*") if p.is_file())
        elif base.is_file() and base.name.startswith("Kconfig"):
            found.add(base)
    return sorted(found)


def discover_defconfigs(root: Path, names: list[str] | None = None) -> list[Path]:
    """Resolve board defconfig(s). ``names`` (from execution_context.build_targets) is
    tried as a path, a bare name under ``**/configs/``, or a ``*defconfig`` glob. With no
    names, discovers ``arch/*/configs/*defconfig`` (bounded, ~dozens of files)."""
    if names:
        out: set[Path] = set()
        for name in names:
            candidate = root / name
            if candidate.is_file():
                out.add(candidate)
                continue
            out.update(p for p in root.rglob(name) if p.is_file())
            if not name.endswith("defconfig"):
                out.update(p for p in root.rglob(f"{name}*defconfig") if p.is_file())
        return sorted(out)
    return sorted(p for p in root.rglob("configs/*defconfig") if p.is_file())


# ── declaration layer ──────────────────────────────────────────────────────────

def scan_symbols(files: list[Path], project_root: Path, *, scope: str, role: str) -> list[dict[str, Any]]:
    """Kconfig symbol definitions with file provenance. One record per definition site
    (a symbol declared in several files yields several records — intentional, so each
    keeps its own locator)."""
    records: list[dict[str, Any]] = []
    for path in files:
        rel = relative_posix(path, project_root)
        claims, _warnings = parse_kconfig(path)
        for claim in claims:
            value = claim.get("value", {})
            records.append({
                "symbol": value.get("symbol"),
                "depends_on": value.get("depends_on", []),
                "selects": value.get("selects", []),
                "implies": value.get("implies", []),
                "defaults": value.get("defaults", []),
                "defined_in": {"file": rel, **claim.get("locator", {})},
                "scope": scope,
                "role": role,
            })
    records.sort(key=lambda r: (r["defined_in"]["file"], r["defined_in"].get("line_start", 0), r["symbol"] or ""))
    return records


def scan_defconfig_settings(files: list[Path], project_root: Path, *, scope: str, role: str) -> list[dict[str, Any]]:
    """``CONFIG_x=value`` requests from board defconfig(s), with file:line provenance."""
    records: list[dict[str, Any]] = []
    for path in files:
        rel = relative_posix(path, project_root)
        claims, _warnings = parse_defconfig(path)
        for claim in claims:
            value = claim.get("value", {})
            records.append({
                "symbol": value.get("symbol"),
                "value": value.get("value"),
                "file": rel,
                "line": claim.get("locator", {}).get("line_start"),
                "scope": scope,
                "role": role,
            })
    records.sort(key=lambda r: (r["file"], r.get("line") or 0, r["symbol"] or ""))
    return records


# ── effective layer (build artifact = ground truth) ─────────────────────────────

def load_effective_config(config_path: Path) -> dict[str, Any]:
    """Parse a built ``.config``/``auto.conf`` into effective symbol values.

    Returns ``{"values": {sym: val}, "not_set": [sym, ...], "source": rel}``. Values keep
    Kconfig form: ``y``/``m``, a quoted string (quotes stripped), or a number.
    """
    values: dict[str, str] = {}
    not_set: list[str] = []
    for raw in config_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        unset = _CONFIG_UNSET.match(line)
        if unset:
            not_set.append(unset.group(1))
            continue
        setm = _CONFIG_SET.match(line)
        if setm:
            val = setm.group(2).strip()
            if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                val = val[1:-1]
            values[setm.group(1)] = val
    return {"values": values, "not_set": sorted(set(not_set)), "source": str(config_path)}


def requested_vs_effective(
    defconfig_settings: list[dict[str, Any]],
    effective: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compare each defconfig request against the effective ``.config``.

    ``honored`` = the request survived into the build. A dropped/changed request is the
    signal Phase 6 audits. When no ``.config`` is available the whole comparison is
    ``resolution: "incomplete"`` (README quality gate) and ``honored`` is None.
    """
    if not effective:
        rows = [{
            "symbol": s["symbol"], "requested": s["value"], "effective": None,
            "honored": None, "defconfig": s["file"],
        } for s in defconfig_settings]
        rows.sort(key=lambda r: r["symbol"] or "")
        return {"source": None, "resolution": "incomplete",
                "reason": "no_built_.config", "requests": rows, "effective_symbol_count": 0}

    values = effective["values"]
    rows = []
    for s in defconfig_settings:
        sym = s["symbol"]
        eff = values.get(sym)
        # Compare on unquoted form; keep raw requested/effective for traceability.
        honored = sym in values and _unquote(eff) == _unquote(s["value"])
        rows.append({
            "symbol": sym,
            "requested": s["value"],
            "effective": eff,
            "honored": honored,
            "defconfig": s["file"],
        })
    rows.sort(key=lambda r: r["symbol"] or "")
    return {
        "source": effective.get("source"),
        "resolution": "complete",
        "requests": rows,
        "effective_symbol_count": len(values),
    }
