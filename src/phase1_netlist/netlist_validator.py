"""Quality-gate validation; findings are structured and deterministic."""
from __future__ import annotations
from typing import Any

def validate_netlist(normalized: dict[str,Any]) -> dict[str,Any]:
    findings=[]
    def add(severity:str, code:str, **context:Any)->None: findings.append({"severity":severity,"code":code,**context})
    components={c.get("refdes"):c for c in normalized.get("components",[]) if c.get("refdes")}
    primitives={p.get("name") for p in normalized.get("primitives",[]) if p.get("name")}
    seen=set()
    for net in normalized.get("nets",[]):
        name=net.get("normalized_name")
        if not name: add("error","empty_net_name", raw_name=net.get("name"))
        if not net.get("nodes") and net.get("kind") != "no_connect_marker": add("warning","empty_net", net=name)
        if name in seen: add("error","duplicate_normalized_net",net=name)
        seen.add(name)
        if net.get("kind")=="no_connect_marker" and net.get("nodes"): add("error","no_connect_has_nodes",net=name)
        for node in net.get("nodes",[]):
            if not node.get("refdes"): add("error","invalid_node_refdes",net=name,node=node)
            elif node["refdes"] not in components: add("error","unresolved_refdes",net=name,refdes=node["refdes"],pin=node.get("pin"))
            if not node.get("pin"): add("error","invalid_pin",net=name,refdes=node.get("refdes"))
    for refdes, component in components.items():
        if not component.get("primitive"): add("warning","component_without_primitive",refdes=refdes)
        elif component["primitive"] not in primitives: add("warning","unresolved_primitive",refdes=refdes,primitive=component["primitive"])
    for warning in normalized.get("parser_warnings",[]): add("warning","parser_warning",detail=warning)
    findings.sort(key=lambda x:(x["severity"],x["code"],str(x)))
    counts={level:sum(f["severity"]==level for f in findings) for level in ("error","warning","info")}
    return {"schema":"netlist-validation-v1","status":"failed" if counts["error"] else "passed_with_warnings" if counts["warning"] else "passed","summary":counts,"findings":findings}
