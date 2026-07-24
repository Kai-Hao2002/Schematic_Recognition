"""Canonical forms and deterministic fingerprints for PST-derived netlists."""
from __future__ import annotations
from collections import defaultdict
import hashlib, re
from typing import Any

NC = re.compile(r"^(?:N/?C|NO[_ -]?CONNECT(?:ION)?)$", re.I)
UNNAMED = re.compile(r"^(?:N\d+|NET[_-]?\d+)$", re.I)
POWER = re.compile(r"^(?:V(?:DD|CC|SS|BAT|BUS|SYS|IN|OUT)|VBUS|VIN|VOUT|AVDD|DVDD|PVDD|\+\d)", re.I)
GND = re.compile(r"^(?:GND|AGND|DGND|PGND|SGND|VSS|GROUND)$", re.I)
OPTION = re.compile(r"\b(?:DNP|DNI|DNS|NF|NOT[ _-]?FITTED|RFU)\b", re.I)

def canonical_text(value: str | None) -> str | None:
    if value is None: return None
    result=re.sub(r"\s+", " ", str(value).strip()).upper()
    return result or None
def normalize_refdes(refdes: str | None) -> str | None:
    if not refdes: return None
    return re.sub(r"\s+", "", refdes).upper()
def normalize_net_name(name: str | None) -> str | None:
    if not name: return None
    value=canonical_text(name)
    return re.sub(r"[\\/:.\-\s]+", "_", value).strip("_") if value else None
def net_kind(name: str | None) -> str:
    canonical=canonical_text(name) or ""
    if NC.fullmatch(canonical): return "no_connect_marker"
    if GND.fullmatch(canonical): return "ground_net"
    if POWER.match(canonical): return "power_net"
    if UNNAMED.fullmatch(canonical): return "unnamed_local_net"
    return "signal_net"
def _fingerprint(value: Any) -> str:
    import json
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",",":"), ensure_ascii=False).encode()).hexdigest()
def _metadata(component: dict[str,Any], primitive_by_name: dict[str,dict[str,Any]]) -> dict[str,Any]:
    primitive=primitive_by_name.get(component.get("primitive"), {})
    return {key: canonical_text(component.get(key) or primitive.get(key)) for key in ("part_number","value","class","package")}

def normalize_netlist(parsed: dict[str,Any]) -> dict[str,Any]:
    canonical_primitives=[]
    for primitive in parsed.get("primitives", []):
        item=dict(primitive); item["name"]=canonical_text(item.get("name"))
        for key in ("part_number", "value", "class", "package"): item[key]=canonical_text(item.get(key))
        canonical_primitives.append(item)
    primitives={p["name"]:p for p in canonical_primitives if p.get("name")}
    components=[]
    for component in parsed.get("components",[]):
        item=dict(component); item["refdes"]=normalize_refdes(item.get("refdes")); item["primitive"]=canonical_text(item.get("primitive"))
        item.update(_metadata(item, primitives)); item["pins"]=[]
        item["assembly_option"] = bool(OPTION.search(" ".join(str(v or "") for v in item.values())))
        ref=item["refdes"]
        for pin in parsed.get("component_pins",{}).get(component.get("refdes"),[]):
            item["pins"].append({"pin":canonical_text(pin.get("pin")),"net":normalize_net_name(pin.get("net")),"raw_net":pin.get("net")})
        signature=sorted((p["pin"] or "",p["net"] or "") for p in item["pins"])
        item["pin_signature"]=_fingerprint(signature)
        components.append(item)
    normalized_nets=[]
    for net in parsed.get("nets",[]):
        raw=net.get("name"); kind=net_kind(raw)
        nodes=[]
        if kind != "no_connect_marker":
            nodes=[{"refdes":normalize_refdes(n.get("refdes")),"pin":canonical_text(n.get("pin")),"pin_label":canonical_text(n.get("pin_label")),"source_line":n.get("source_line")} for n in net.get("nodes",[])]
        item={"name":raw,"normalized_name":normalize_net_name(raw),"kind":kind,"nodes":sorted(nodes,key=lambda x:(x["refdes"] or "",x["pin"] or "")),"source_lines":net.get("source_lines",[])}
        item["neighbourhood_fingerprint"]=_fingerprint([(n["refdes"],n["pin"]) for n in item["nodes"]])
        normalized_nets.append(item)
    # Merge aliases with identical canonical names while retaining all raw names as provenance.
    merged:dict[str,dict[str,Any]]={}
    for net in normalized_nets:
        key=net["normalized_name"] or net["name"]
        if key not in merged: merged[key]={**net,"aliases":[net["name"]]}
        else:
            merged[key]["aliases"].append(net["name"]); merged[key]["nodes"].extend(net["nodes"])
    for net in merged.values(): net["nodes"]=sorted({(n["refdes"],n["pin"],n.get("pin_label"),n.get("source_line")):n for n in net["nodes"]}.values(),key=lambda n:(n["refdes"] or "",n["pin"] or ""))
    return {"schema":"pst-normalized-v1","components":sorted(components,key=lambda x:x["refdes"] or ""),"nets":sorted(merged.values(),key=lambda x:x["normalized_name"] or ""),"primitives":canonical_primitives,"parser_warnings":parsed.get("parser_warnings",[])}
