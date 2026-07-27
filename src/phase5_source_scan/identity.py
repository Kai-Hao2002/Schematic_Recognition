"""Phase 5 / Phase 6 shared — device-tree node semantic identity.

README §534-539: a DTS node must NOT be matched on ``compatible`` alone. The primary
match key is ``(compatible, parent_bus_path, reg)``, optionally reinforced by
interrupts / supply phandle / pinctrl group / label / alias. This module is the single
source of truth for that normalization so Phase 5 (source inventory) and Phase 6
(matchers) can never drift apart.
"""
from __future__ import annotations

import re
from typing import Any

_MULTISLASH = re.compile(r"/{2,}")


def normalize_path(path: str) -> str:
    """Collapse duplicate slashes and strip a trailing slash. Preserves a leading ``&``
    override anchor (e.g. ``&lpi2c3`` / ``&lpi2c3/touch@5d``) and the root ``/``."""
    p = (path or "").strip()
    if not p:
        return ""
    p = _MULTISLASH.sub("/", p)
    if len(p) > 1:
        p = p.rstrip("/")
    return p or "/"


def parent_path(path: str) -> str:
    """Path of the parent node (the bus/container). ``""`` when there is no parent."""
    p = normalize_path(path)
    if p in ("", "/"):
        return ""
    if p.startswith("&") and "/" not in p:
        return ""  # a bare override anchor has no resolvable parent at declaration time
    idx = p.rfind("/")
    if idx < 0:
        return ""
    return p[:idx] if idx > 0 else "/"


def unit_address(path: str) -> str | None:
    """The ``@<addr>`` unit address of the leaf node, or None."""
    p = normalize_path(path)
    leaf = p.rsplit("/", 1)[-1] if "/" in p else p
    if "@" in leaf:
        return leaf.split("@", 1)[1] or None
    return None


def primary_compatible(compatibles: list[str] | None) -> str | None:
    """The most specific compatible — by DTS convention the first listed."""
    for c in compatibles or []:
        if c:
            return c
    return None


def normalize_reg(value: Any) -> str | None:
    """Canonicalize a reg / unit-address token to ``0x<hex>`` so representations that
    mean the same address compare equal: ``"5d"`` == ``"0x5d"``, ``"44340000"`` ==
    ``"0x44340000"``. Multi-cell reg (``"0x0 0x44340000 ..."``) uses the first cell.
    Non-hex tokens fall back to their lowercased raw form."""
    if value in (None, ""):
        return None
    token = str(value).strip().lstrip("<").rstrip(">").split()[0] if str(value).strip() else ""
    if not token:
        return None
    try:
        return hex(int(token, 16))  # handles both "0x5d" and bare-hex "5d"/"44340000"
    except ValueError:
        try:
            return hex(int(token))
        except ValueError:
            return token.lower()


def node_identity(compatibles: list[str] | None, path: str, reg: Any = None) -> dict[str, Any]:
    """Build the semantic identity dict. ``reg`` falls back to the unit address when no
    explicit ``reg`` value is given (the unit address is the more stable signal), and is
    normalized so declaration-side and effective-side representations match."""
    ua = unit_address(path)
    reg_value = reg if reg not in (None, "") else ua
    return {
        "compatible": primary_compatible(compatibles),
        "parent_bus": parent_path(path),
        "reg": normalize_reg(reg_value),
    }


def identity_key(identity: dict[str, Any]) -> tuple[str, str, str]:
    """Hashable key for indexing/matching. None components normalize to ``""``."""
    return (
        str(identity.get("compatible") or ""),
        str(identity.get("parent_bus") or ""),
        str(identity.get("reg") or ""),
    )
