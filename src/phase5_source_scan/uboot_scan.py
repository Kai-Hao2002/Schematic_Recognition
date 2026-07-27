"""Phase 5 — U-Boot source scan. Kept SEPARATE from the kernel inventory (README §561).

U-Boot shares the kernel's Kconfig/defconfig format and DTS syntax, so this module REUSES
``kconfig_scan`` + ``dts_declaration`` + ``dts_resolution`` with ``scope="uboot"`` and adds
the U-Boot specifics:
  * legacy board config headers — ``include/configs/*.h`` ``#define CONFIG_*``
  * U-Boot DTS locations (``arch/arm/dts``, ``arch/arm64/dts``, ``dts/``)
  * the control dtb (``u-boot.dtb``) for the effective layer

Effective layer follows the same build-artifact-as-ground-truth rule as the kernel: the
built ``.config`` and the decompiled ``u-boot.dtb`` are authoritative; their absence yields
``resolution_source:"unavailable"``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from phase3_knowledge.utils import read_text_with_fallback, relative_posix

from . import dts_declaration, dts_resolution, kconfig_scan

_DEFINE = re.compile(r"^\s*#\s*define\s+(CONFIG_[A-Za-z0-9_]+)(?:\s+(.*?))?\s*$")
_UBOOT_DTS_BASES = ("arch/arm/dts", "arch/arm64/dts", "dts")


def discover_uboot_dts(root: Path, tokens: set[str]) -> list[Path]:
    bases = [root / rel for rel in _UBOOT_DTS_BASES if (root / rel).is_dir()] or [root]
    found: set[Path] = set()
    for base in bases:
        for pattern in ("*.dts", "*.dtsi"):
            for path in base.rglob(pattern):
                if path.is_file() and any(tok in path.name.lower() for tok in tokens):
                    found.add(path)
    return sorted(found)


def scan_config_headers(root: Path, project_root: Path, *, role: str) -> list[dict[str, Any]]:
    """Legacy ``#define CONFIG_*`` board headers under ``include/configs/`` with file:line."""
    records: list[dict[str, Any]] = []
    cfg_dir = root / "include" / "configs"
    if not cfg_dir.is_dir():
        return records
    for path in sorted(cfg_dir.rglob("*.h")):
        rel = relative_posix(path, project_root)
        for line_no, line in enumerate(read_text_with_fallback(path).splitlines(), 1):
            m = _DEFINE.match(line)
            if m:
                records.append({
                    "symbol": m.group(1),
                    "value": (m.group(2) or "").strip() or None,
                    "file": rel, "line": line_no,
                    "scope": "uboot", "role": role, "kind": "config_header_define",
                })
    return records


def build_inventory(
    root: Path, project_root: Path, *,
    tokens: set[str], defconfig_name: str | None, role: str,
    kconfig_symbol_subdirs: list[str] | None = None,
) -> dict[str, Any]:
    """Declaration layer for one U-Boot root."""
    tree = dts_declaration.scan_dts_tree(discover_uboot_dts(root, tokens), project_root, role=role)
    defconfig_files = kconfig_scan.discover_defconfigs(root, names=[defconfig_name] if defconfig_name else None)
    defconfig_settings = kconfig_scan.scan_defconfig_settings(defconfig_files, project_root, scope="uboot", role=role)
    config_headers = scan_config_headers(root, project_root, role=role)
    kconfig_symbols: list[dict[str, Any]] = []
    if kconfig_symbol_subdirs:
        kfiles = kconfig_scan.discover_kconfig_files(root, kconfig_symbol_subdirs)
        kconfig_symbols = kconfig_scan.scan_symbols(kfiles, project_root, scope="uboot", role=role)
    return {
        "dts_nodes": tree["dts_nodes"],
        "dts_includes": tree["dts_includes"],
        "defconfig_settings": defconfig_settings,
        "config_headers": config_headers,
        "kconfig_symbols": kconfig_symbols,
        "unresolved": tree["unresolved"],
    }


def find_control_dtb(root: Path | None) -> Path | None:
    """The U-Boot control dtb (``u-boot.dtb``), if built."""
    if root is None or not root.exists():
        return None
    direct = root / "u-boot.dtb"
    if direct.is_file():
        return direct
    for hit in sorted(root.rglob("u-boot.dtb")):
        if hit.is_file():
            return hit
    return None


def build_resolution(
    root: Path | None, *,
    dts_nodes: list[dict[str, Any]],
    defconfig_settings: list[dict[str, Any]],
) -> dict[str, Any]:
    """Effective layer for the audit U-Boot root (control dtb + built .config)."""
    dts_res = dts_resolution.resolve(find_control_dtb(root), dts_nodes)
    config = (root / ".config") if root else None
    effective = kconfig_scan.load_effective_config(config) if (config and config.is_file()) else None
    kconfig_eff = kconfig_scan.requested_vs_effective(defconfig_settings, effective)
    return {
        "resolution_source": dts_res["resolution_source"],
        "dts": dts_res["dts"],
        "kconfig": kconfig_eff,
        "unresolved": dts_res["unresolved"],
        "warnings": dts_res["warnings"],
        "stats": dts_res["stats"],
    }
