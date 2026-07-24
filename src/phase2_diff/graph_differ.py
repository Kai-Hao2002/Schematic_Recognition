"""Deterministic net and component diff for hardware-graph-v2 documents."""
from __future__ import annotations
from typing import Any
from .component_matcher import match_components
from .mapping import confirmed_net_aliases

def _index(items: list[dict[str,Any]], key: str) -> dict[str,dict[str,Any]]:
    return {x[key]:x for x in items if x.get(key) is not None}
def _node_set(net:dict[str,Any], mapping:dict[str,str]|None=None) -> set[tuple[str,str]]:
    mapping=mapping or {}
    return {(mapping.get(n.get("refdes"), n.get("refdes")), n.get("pin")) for n in net.get("nodes",[]) if n.get("refdes") and n.get("pin")}
def _evidence(nodes:set[tuple[str,str]]) -> list[dict[str,str]]: return [{"refdes":r,"pin":p} for r,p in sorted(nodes)]

def diff_graphs(baseline_graph:dict[str,Any], custom_graph:dict[str,Any], *, mapping:dict[str,Any]|None=None) -> dict[str,Any]:
    match_result=match_components(baseline_graph,custom_graph,mapping=mapping)
    forward={m["baseline_refdes"]:m["custom_refdes"] for m in match_result["matches"]}
    base_nets=_index(baseline_graph.get("nets",[]),"normalized_name")
    aliases=confirmed_net_aliases(mapping); custom_nets={}
    alias_conflicts=[]
    for net in custom_graph.get("nets",[]):
        raw_key=net.get("normalized_name"); key=aliases.get(raw_key,raw_key)
        if key in custom_nets: alias_conflicts.append(key)
        else: custom_nets[key]=net
    net_diff=[]
    for name in sorted(set(base_nets)|set(custom_nets)):
        b,c=base_nets.get(name),custom_nets.get(name)
        if not b:
            net_diff.append({"status":"added","normalized_name":name,"custom":{"name":c.get("name"),"kind":c.get("kind"),"nodes":_evidence(_node_set(c))}}); continue
        if not c:
            net_diff.append({"status":"removed","normalized_name":name,"baseline":{"name":b.get("name"),"kind":b.get("kind"),"nodes":_evidence(_node_set(b))}}); continue
        b_nodes=_node_set(b,forward); c_nodes=_node_set(c)
        added=c_nodes-b_nodes; removed=b_nodes-c_nodes
        status="unchanged" if not added and not removed and b.get("kind")==c.get("kind") else "modified"
        net_diff.append({"status":status,"normalized_name":name,"kind":{"baseline":b.get("kind"),"custom":c.get("kind")},"added_nodes":_evidence(added),"removed_nodes":_evidence(removed),"baseline_node_evidence":_evidence(_node_set(b)),"custom_node_evidence":_evidence(c_nodes)})
    base_components=_index(baseline_graph.get("components",[]),"refdes"); custom_components=_index(custom_graph.get("components",[]),"refdes")
    component_diff=[]
    for m in match_result["matches"]:
        b,c=base_components[m["baseline_refdes"]],custom_components[m["custom_refdes"]]
        changed={k:{"baseline":b.get(k),"custom":c.get(k)} for k in ("primitive","part_number","value","package","class") if b.get(k)!=c.get(k)}
        component_diff.append({"status":"modified" if changed else "unchanged","baseline_refdes":m["baseline_refdes"],"custom_refdes":m["custom_refdes"],"match_type":m["match_type"],"confidence":m["confidence"],"score":m["score"],"changed_metadata":changed,"match_evidence":m["evidence"]})
    for ref in match_result["unmatched_baseline"]: component_diff.append({"status":"removed","baseline_refdes":ref,"evidence":"no_unambiguous_component_match"})
    for ref in match_result["unmatched_custom"]: component_diff.append({"status":"added","custom_refdes":ref,"evidence":"no_unambiguous_component_match"})
    component_diff.sort(key=lambda x:(x["status"],x.get("baseline_refdes", ""),x.get("custom_refdes", "")))
    summary={key:sum(x["status"]==key for x in net_diff) for key in ("added","removed","modified","unchanged")}
    component_summary={key:sum(x["status"]==key for x in component_diff) for key in ("added","removed","modified","unchanged")}
    return {"schema":"hardware-graph-diff-v1","baseline_board":baseline_graph.get("board"),"custom_board":custom_graph.get("board"),"status":"completed","comparability":{"status":"review_required","reason":"Boards have different root drawings; topology is comparable but component identity is conservative."},"summary":{"nets":summary,"components":component_summary,"matched_components":len(match_result["matches"]),"ambiguous_component_candidates":len(match_result["ambiguous_candidates"])},"mapping":{"applied":mapping is not None,"explicit_component_mappings":match_result.get("explicit_mapping_count",0),"confirmed_net_aliases":len(aliases),"alias_conflicts":sorted(set(alias_conflicts))},"component_matches":match_result,"net_differences":net_diff,"component_differences":component_diff}
