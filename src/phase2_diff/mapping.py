"""Validation and normalisation for engineer-reviewed board mapping files."""
from __future__ import annotations
from typing import Any

CONFIRMED = "confirmed"

def _refs(graph: dict[str, Any]) -> set[str]:
    return {str(c["refdes"]) for c in graph.get("components", []) if c.get("refdes")}
def _nets(graph: dict[str, Any]) -> set[str]:
    return {str(n["normalized_name"]) for n in graph.get("nets", []) if n.get("normalized_name")}
def _normal(value: Any) -> str | None:
    if value is None: return None
    text = str(value).strip().upper()
    return text or None

def validate_mapping(mapping: dict[str, Any] | None, baseline_graph: dict[str, Any], custom_graph: dict[str, Any]) -> dict[str, Any]:
    """Validate confirmed mappings before they influence a hardware diff.

    Only confirmed entries are authoritative. Provisional/rejected/deprecated entries
    remain in the file for review traceability but do not alter the graph diff.
    """
    if mapping is None:
        return {"schema":"board-mapping-validation-v1", "status":"not_provided", "findings":[]}
    findings: list[dict[str, Any]] = []
    def add(severity: str, code: str, **context: Any) -> None: findings.append({"severity":severity,"code":code,**context})
    if mapping.get("schema") != "board-mapping-v1": add("error","unsupported_mapping_schema",actual=mapping.get("schema"))
    base_board, custom_board = baseline_graph.get("board",{}), custom_graph.get("board",{})
    for side, expected, actual in (("baseline",base_board,mapping.get("baseline_board",{})),("custom",custom_board,mapping.get("custom_board",{}))):
        for key in ("id","root_drawing"):
            if actual.get(key) and expected.get(key) and actual[key] != expected[key]:
                add("error","mapping_board_mismatch",side=side,field=key,expected=expected[key],actual=actual[key])
    base_refs, custom_refs, base_nets, custom_nets = _refs(baseline_graph),_refs(custom_graph),_nets(baseline_graph),_nets(custom_graph)
    seen_base: dict[str,int]={}; seen_custom: dict[str,int]={}
    for index,item in enumerate(mapping.get("component_mappings",[])):
        if item.get("status") != CONFIRMED: continue
        b,c=item.get("baseline_refdes"),item.get("custom_refdes")
        if not b or not c: add("error","mapping_missing_component_refdes",index=index); continue
        if b not in base_refs: add("error","mapping_unknown_baseline_refdes",index=index,baseline_refdes=b)
        if c not in custom_refs: add("error","mapping_unknown_custom_refdes",index=index,custom_refdes=c)
        if b in seen_base: add("error","mapping_duplicate_baseline_refdes",index=index,baseline_refdes=b,first_index=seen_base[b])
        if c in seen_custom: add("error","mapping_duplicate_custom_refdes",index=index,custom_refdes=c,first_index=seen_custom[c])
        seen_base[b]=index;seen_custom[c]=index
    seen_alias_base:dict[str,int]={};seen_alias_custom:dict[str,int]={}
    for index,item in enumerate(mapping.get("net_aliases",[])):
        if item.get("status") != CONFIRMED: continue
        b,c=_normal(item.get("baseline")),_normal(item.get("custom"))
        if not b or not c: add("error","mapping_missing_net_name",index=index);continue
        if b not in base_nets:add("error","mapping_unknown_baseline_net",index=index,baseline=b)
        if c not in custom_nets:add("error","mapping_unknown_custom_net",index=index,custom=c)
        if b in seen_alias_base:add("error","mapping_duplicate_baseline_net",index=index,baseline=b,first_index=seen_alias_base[b])
        if c in seen_alias_custom:add("error","mapping_duplicate_custom_net",index=index,custom=c,first_index=seen_alias_custom[c])
        seen_alias_base[b]=index;seen_alias_custom[c]=index
    findings.sort(key=lambda x:(x["severity"],x["code"],str(x)))
    return {"schema":"board-mapping-validation-v1","status":"failed" if any(x["severity"]=="error" for x in findings) else "passed","summary":{"error":sum(x["severity"]=="error" for x in findings),"warning":sum(x["severity"]=="warning" for x in findings)},"findings":findings}

def confirmed_component_mappings(mapping: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [x for x in (mapping or {}).get("component_mappings",[]) if x.get("status")==CONFIRMED and x.get("baseline_refdes") and x.get("custom_refdes")]
def confirmed_net_aliases(mapping: dict[str, Any] | None) -> dict[str,str]:
    """Return custom normalized net name -> baseline normalized net name."""
    return {_normal(x["custom"]):_normal(x["baseline"]) for x in (mapping or {}).get("net_aliases",[]) if x.get("status")==CONFIRMED and _normal(x.get("baseline")) and _normal(x.get("custom"))}
