"""Defensive PST ASCII parser. It preserves ambiguous records as parser warnings."""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import re
from typing import Any

_TOKEN = re.compile(r'"([^\"]*)"|\'([^\']*)\'|([^\s,;=]+)')
KEY_ALIASES = {"NET_NAME":"net", "NET":"net", "NODE_NAME":"node", "NODE":"node", "REFDES":"refdes", "REF_DES":"refdes", "REFERENCE":"refdes", "PART_NAME":"refdes", "PRIMITIVE":"primitive", "PRIMITIVE_NAME":"primitive", "PART_NUMBER":"part_number", "PARTNO":"part_number", "VALUE":"value", "CLASS":"class", "PACKAGE":"package", "PIN_NAME":"pin", "PIN":"pin", "PIN_NUMBER":"pin"}

def _text(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try: return data.decode(enc)
        except UnicodeDecodeError: continue
    return data.decode("utf-8", errors="replace")
def _tokens(value: str) -> list[str]: return [next(v for v in m.groups() if v is not None).strip() for m in _TOKEN.finditer(value)]
def _value(line: str, key: str) -> list[str]:
    m = re.search(r"\b"+re.escape(key)+r"\b\s*(?:=|:|\s)\s*(.*)$", line, re.I)
    return _tokens(m.group(1)) if m else []
def _clean(value: str) -> str: return value.strip().strip('"\'{}[](),;')
def normalize_refdes(value: str | None) -> str | None: return re.sub(r"\s+", "", value).upper() if value else None

def _node_from_tokens(tokens: list[str]) -> tuple[str | None, str | None, str | None]:
    if not tokens: return None, None, None
    # Common forms: U1.12, U1 12, U1.12 PIN_LABEL; split only final separator.
    first = _clean(tokens[0]); refdes = pin = None
    m = re.match(r"^(.+?)[./:](.+)$", first)
    if m: refdes, pin = m.group(1), m.group(2)
    elif len(tokens) >= 2: refdes, pin = first, _clean(tokens[1])
    else: refdes = first
    label = _clean(tokens[2]) if len(tokens) >= 3 else None
    return refdes or None, pin or None, label or None

class PSTParser:
    def __init__(self, netlist_dir: str | Path): self.netlist_dir = Path(netlist_dir)
    def parse(self) -> dict[str, Any]:
        warnings: list[dict[str, Any]] = []
        nets = self._parse_nets(self.netlist_dir / "pstxnet.dat", warnings)
        components = self._parse_parts(self.netlist_dir / "pstxprt.dat", warnings)
        primitives = self._parse_chips(self.netlist_dir / "pstchip.dat", warnings)
        component_pins: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for net in nets:
            for node in net["nodes"]:
                if node["refdes"]: component_pins[node["refdes"]].append({"pin":node["pin"], "net":net["name"], "pin_label":node.get("pin_label")})
        return {"schema":"pst-parsed-v1", "nets":nets, "components":sorted(components.values(), key=lambda x:x["refdes"]),
                "primitives":sorted(primitives.values(), key=lambda x:x["name"]), "component_pins":dict(sorted(component_pins.items())), "parser_warnings":warnings}
    def _parse_nets(self, path: Path, warnings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not path.is_file(): return []
        nets: list[dict[str, Any]] = []; current = None; awaiting_net_name = False
        for line_no, raw in enumerate(_text(path).splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith(("#", "//", ";")): continue
            # Cadence/PSTWRITER 17.x writes NET_NAME on one line and its quoted
            # name on the following line.  Earlier variants can write it inline.
            if awaiting_net_name:
                candidate = _clean(line.rstrip(":"))
                if candidate and not re.match(r"^(?:NET_NAME|NODE_NAME)\b", candidate, re.I):
                    current = {"name": candidate, "nodes": [], "source_lines": [line_no - 1, line_no]}
                    nets.append(current); awaiting_net_name = False
                    continue
                warnings.append({"file": "pstxnet.dat", "line": line_no - 1, "code": "missing_net_name"})
                awaiting_net_name = False
            if re.match(r"^NET_NAME\s*$", line, re.I):
                awaiting_net_name = True
                continue
            values = _value(line, "NET_NAME")
            if values:
                current = {"name": _clean(values[0]), "nodes": [], "source_lines": [line_no]}
                nets.append(current); continue
            if re.match(r"^NODE_NAME\b", line, re.I):
                values = _value(line, "NODE_NAME")
                if current is None:
                    warnings.append({"file": "pstxnet.dat", "line": line_no, "code": "node_without_net", "text": raw}); continue
                refdes, pin, label = _node_from_tokens(values)
                current["nodes"].append({"refdes": refdes, "pin": pin, "pin_label": label, "source_line": line_no})
        if awaiting_net_name:
            warnings.append({"file": "pstxnet.dat", "line": line_no, "code": "missing_net_name"})
        return nets
    def _parse_parts(self, path: Path, warnings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Parse PSTWRITER EXPANDEDPARTLIST plus legacy key/value records."""
        if not path.is_file(): return {}
        out: dict[str, dict[str, Any]] = {}; current: dict[str, Any] = {}
        def flush() -> None:
            nonlocal current
            ref = current.get("refdes")
            if ref:
                out[ref] = {"refdes": ref, "primitive": current.get("primitive"),
                            "section": current.get("section"), "hierarchy": current.get("hierarchy"),
                            "source": "pstxprt"}
            current = {}
        lines = _text(path).splitlines()
        index = 0
        while index < len(lines):
            line = lines[index].strip(); index += 1
            if not line or line.startswith(("#", "//", ";")): continue
            # PSTWRITER 17: PART_NAME followed by: C1 'CAP_NP_...':;
            if re.fullmatch(r"PART_NAME", line, re.I):
                flush()
                while index < len(lines) and not lines[index].strip(): index += 1
                if index < len(lines):
                    record = lines[index].strip(); index += 1
                    match = re.match(r"([^\s]+)\s+['\"](.*?)['\"]\s*:?;?", record)
                    if match: current = {"refdes": normalize_refdes(match.group(1)), "primitive": match.group(2).strip()}
                    else: warnings.append({"file":"pstxprt.dat", "line":index, "code":"unparsed_part_name", "text":record})
                continue
            section = re.match(r"SECTION_NUMBER\s+(.+)$", line, re.I)
            if section and current: current["section"] = _clean(section.group(1)); continue
            # P_PATH identifies CAD hierarchy; keep a compact source value.
            hierarchy = re.search(r"\bP_PATH\s*=\s*['\"]([^'\"]+)", line, re.I)
            if hierarchy and current: current["hierarchy"] = hierarchy.group(1); continue
            # Compatibility with inline key/value PST variants.
            for raw_key, field in {**KEY_ALIASES, "SECTION":"section", "HIERARCHY":"hierarchy", "SOURCE_HIERARCHY":"hierarchy"}.items():
                vals = _value(line, raw_key)
                if vals:
                    if field == "refdes":
                        if current.get("refdes") and normalize_refdes(vals[0]) != current["refdes"]: flush()
                        current["refdes"] = normalize_refdes(vals[0])
                    elif field == "primitive": current[field] = _clean(vals[0])
                    elif field in {"section", "hierarchy"}: current[field] = _clean(vals[0])
                    break
        flush(); return out

    def _parse_chips(self, path: Path, warnings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Parse PSTWRITER LIBRARY_PARTS primitive/body/pin blocks."""
        if not path.is_file(): return {}
        out: dict[str, dict[str, Any]] = {}; current: dict[str, Any] | None = None; pending_pin: str | None = None
        def flush() -> None:
            nonlocal current, pending_pin
            if current and current.get("name"): out[current["name"]] = current
            current = None; pending_pin = None
        for line_no, raw in enumerate(_text(path).splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith(("#", "//", ";")): continue
            match = re.match(r"primitive\s+['\"](.*?)['\"]\s*;?", line, re.I)
            if match:
                flush(); current = {"name": match.group(1).strip(), "pins": []}; continue
            if re.match(r"end_primitive\s*;?", line, re.I): flush(); continue
            if current is None: continue
            # Within a `pin` block PSTWRITER writes a quoted pin identifier alone.
            pin = re.match(r"['\"](.*?)['\"]\s*:\s*$", line)
            if pin: pending_pin = pin.group(1).strip(); continue
            number = re.search(r"\bPIN_NUMBER\s*=\s*['\"]?\(?([^'\")]+)\)?", line, re.I)
            if number:
                current["pins"].append({"number": number.group(1).strip(), "name": pending_pin, "source_line": line_no}); pending_pin = None; continue
            # WNC PSTWRITER exports WNC_PN as the internal approved part number
            # and JEDEC_TYPE as the footprint/package descriptor. Preserve raw
            # metadata as well so future rules can be added without reparsing.
            property_match = re.match(r"([A-Z][A-Z0-9_]*)\s*=\s*['\"](.*?)['\"]\s*;?", line, re.I)
            if property_match:
                raw_key, raw_value = property_match.group(1).upper(), property_match.group(2).strip()
                current.setdefault("raw_metadata", {})[raw_key] = raw_value
                field = {"PART_NUMBER":"part_number", "PARTNO":"part_number", "WNC_PN":"part_number",
                         "VALUE":"value", "CLASS":"class", "PACKAGE":"package", "JEDEC_TYPE":"package"}.get(raw_key)
                if field and (not current.get(field) or raw_key in {"PART_NUMBER", "PARTNO", "WNC_PN"}):
                    current[field] = raw_value
                continue
            # Legacy single-line form.
            vals = _value(line, "PIN_NAME") or (_value(line, "PIN") if re.match(r"^PIN\b", line, re.I) else [])
            if vals: current["pins"].append({"number":_clean(vals[0]), "name":_clean(vals[1]) if len(vals)>1 else None, "source_line":line_no})
        flush(); return out

def parse_pst_bundle(netlist_dir: str | Path) -> dict[str, Any]: return PSTParser(netlist_dir).parse()
