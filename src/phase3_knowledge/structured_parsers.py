from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .utils import read_text_with_fallback


def _line_for(text: str, token: str) -> int | None:
    match = re.search(rf"(?m)^.*{re.escape(token)}.*$", text)
    return text[:match.start()].count("\n") + 1 if match else None


def parse_binding(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse YAML bindings without using LLM; claims retain a source line locator."""
    try:
        import yaml
    except ImportError:
        return [], ["pyyaml_not_installed: binding indexed as text only; install pyyaml to extract structured compatible/property evidence"]
    text = read_text_with_fallback(path)
    warnings: list[str] = []
    try:
        payload = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        return [], [f"yaml_parse_failed: {exc}"]
    if not isinstance(payload, dict):
        return [], ["yaml_root_not_mapping"]

    records: list[dict[str, Any]] = []
    props = payload.get("properties", {})
    compatible = []
    if isinstance(props, dict):
        comp = props.get("compatible", {})
        if isinstance(comp, dict):
            enum = comp.get("enum", [])
            const = comp.get("const")
            if isinstance(enum, list):
                compatible.extend(str(v) for v in enum if isinstance(v, (str, int, float)))
            if const is not None:
                compatible.append(str(const))
    required = payload.get("required", [])
    if not isinstance(required, list):
        required = []

    if compatible:
        line = _line_for(text, "compatible") or 1
        records.append({
            "kind": "compatible",
            "claim": f"Binding declares compatible value(s): {', '.join(sorted(set(compatible)))}",
            "value": sorted(set(compatible)),
            "locator": {"line_start": line, "line_end": line},
            "confidence": "confirmed",
        })
    if isinstance(props, dict):
        for name, definition in sorted(props.items()):
            if not isinstance(definition, dict):
                definition = {}
            line = _line_for(text, f"{name}:") or _line_for(text, name) or 1
            details = {key: definition[key] for key in ("description", "type", "$ref", "enum", "const", "maxItems", "minItems") if key in definition}
            records.append({
                "kind": "property",
                "claim": f"Binding defines property '{name}'",
                "value": {"name": name, "required": name in required, "details": details},
                "locator": {"line_start": line, "line_end": line},
                "confidence": "confirmed",
            })
    return records, warnings


def parse_kconfig(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    text = read_text_with_fallback(path)
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    current: dict[str, Any] | None = None
    start_line = 0

    def finish(end_line: int) -> None:
        nonlocal current
        if current is None:
            return
        current["locator"] = {"line_start": start_line, "line_end": max(start_line, end_line)}
        current["confidence"] = "confirmed"
        records.append(current)
        current = None

    for line_no, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^\s*(?:menuconfig|config)\s+([A-Za-z0-9_]+)", line)
        if match:
            finish(line_no - 1)
            start_line = line_no
            current = {"kind": "kconfig_symbol", "symbol": match.group(1), "depends_on": [], "selects": [], "implies": [], "defaults": []}
            continue
        if current is None:
            continue
        dep = re.match(r"^\s*depends on\s+(.+)$", line)
        select = re.match(r"^\s*select\s+([A-Za-z0-9_]+)", line)
        imply = re.match(r"^\s*imply\s+([A-Za-z0-9_]+)", line)
        default = re.match(r"^\s*default\s+(.+)$", line)
        if dep:
            current["depends_on"].append(dep.group(1).strip())
        elif select:
            current["selects"].append(select.group(1))
        elif imply:
            current["implies"].append(imply.group(1))
        elif default:
            current["defaults"].append(default.group(1).strip())
    finish(len(text.splitlines()))
    for item in records:
        item["claim"] = f"Kconfig defines symbol {item['symbol']}"
        item["value"] = {key: item[key] for key in ("symbol", "depends_on", "selects", "implies", "defaults")}
    return records, warnings


def parse_defconfig(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    records = []
    for line_no, line in enumerate(read_text_with_fallback(path).splitlines(), 1):
        match = re.match(r"^(CONFIG_[A-Za-z0-9_]+)=(.+)$", line.strip())
        if match:
            records.append({"kind": "defconfig_symbol", "claim": f"Defconfig sets {match.group(1)}={match.group(2)}", "value": {"symbol": match.group(1), "value": match.group(2)}, "locator": {"line_start": line_no, "line_end": line_no}, "confidence": "confirmed"})
    return records, []
