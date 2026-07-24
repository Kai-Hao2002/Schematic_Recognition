"""Deterministic review prioritisation for hardware-graph-diff-v1.
This module classifies existing diff evidence only; it never alters connectivity
or identity mappings.
"""
from __future__ import annotations
from collections import Counter
from typing import Any
SCHEMA="hardware-graph-diff-review-v1"
PASSIVE_PREFIXES=("R","C","L","FB","D"); TESTPOINT_PREFIXES=("TP",); CONNECTOR_PREFIXES=("J","P"); CORE_PREFIXES=("U","M","Y","X")
def _refs(nodes:list[dict[str,Any]])->set[str]: return {str(n.get("refdes")) for n in nodes if n.get("refdes")}
def _is_low_impact(ref:str)->bool: return ref.startswith(TESTPOINT_PREFIXES+PASSIVE_PREFIXES)
def _interface_group(name:str)->str:
 n=name.upper()
 for label,prefixes in (("wireless_rf",("ANT","WL_","WIFI","BT_","SDIO","PCM_","SD3_")),("memory_ddr",("DRAM","LPD4","DDR")),("storage_emmc",("SD1_","EMMC")),("usb",("USB","TYPEC","CC")),("power_pmic",("VDD","VCC","PMIC","POR","PWR")),("debug_boot",("JTAG","BOOT","UART","SWCFG","HW_ID")),("display_camera",("CSI","DSI","MIPI"))):
  if n.startswith(prefixes): return label
 return "other"
def _classify_modified(item:dict[str,Any])->tuple[str,str,str]:
 delta=_refs(item.get("added_nodes",[]))|_refs(item.get("removed_nodes",[]))
 if not delta:return "no_node_delta","P3","Net kind changed or no node-level delta is recorded."
 core={r for r in delta if r.startswith(CORE_PREFIXES)}; connectors={r for r in delta if r.startswith(CONNECTOR_PREFIXES)}; low={r for r in delta if _is_low_impact(r)}; other=delta-core-connectors-low
 if core:return "core_endpoint_change","P1","A core endpoint is present in the node delta: "+", ".join(sorted(core))+"."
 if connectors and not other:return "connector_exposure_change","P2","Connector exposure changed; remaining delta is connector, passive, or test-point only."
 if all(r.startswith(TESTPOINT_PREFIXES) for r in delta):return "test_point_only","P4","Only test-point nodes differ."
 if all(_is_low_impact(r) for r in delta):return "passive_or_test_point_only","P3","Only passive and/or test-point nodes differ."
 return "topology_change_review_required","P2","Delta contains non-passive non-connector endpoints requiring schematic review."
def _classify_added_removed(item:dict[str,Any], matched_refs:set[str])->tuple[str,str,str]:
 side=(item.get("custom") if item.get("status")=="added" else item.get("baseline")) or {}; kind=side.get("kind"); refs=_refs(side.get("nodes",[]))
 if kind=="no_connect_marker":return "no_connect_marker","excluded","No-connect marker; not an electrical net."
 if any(r.startswith(("U","M")) and r not in matched_refs for r in refs):return "unmatched_core_feature","P1","Added/removed net has an unmatched IC or RF-module endpoint."
 if any(r.startswith(CONNECTOR_PREFIXES) for r in refs):return "connector_interface_change","P2","Added/removed net is exposed through a connector."
 if refs and all(_is_low_impact(r) for r in refs):return "passive_local_net","P4","Only passive/test-point endpoints are present."
 if kind=="unnamed_local_net":return "unnamed_local_net","P4","Generated local net name; do not create a net alias without schematic evidence."
 return "added_removed_named_net","P2","Named net added or removed; review functional endpoints before mapping."
def build_diff_review(diff:dict[str,Any])->dict[str,Any]:
 if diff.get("schema")!="hardware-graph-diff-v1":raise ValueError("Expected hardware-graph-diff-v1 input.")
 if diff.get("status")!="completed":raise ValueError("A completed hardware graph diff is required.")
 queue=[]; excluded=[]
 matched_refs={r for m in diff.get("component_matches",{}).get("matches",[]) for r in (m.get("baseline_refdes"),m.get("custom_refdes")) if r}
 for item in diff.get("net_differences",[]):
  status=item.get("status")
  if status=="unchanged":continue
  category,priority,rationale=_classify_modified(item) if status=="modified" else _classify_added_removed(item,matched_refs)
  entry={"normalized_name":item.get("normalized_name"),"diff_status":status,"category":category,"priority":priority,"interface_group":_interface_group(str(item.get("normalized_name",""))),"rationale":rationale,"added_nodes":item.get("added_nodes",item.get("custom",{}).get("nodes",[])),"removed_nodes":item.get("removed_nodes",item.get("baseline",{}).get("nodes",[]))}
  (excluded if priority=="excluded" else queue).append(entry)
 order={"P1":1,"P2":2,"P3":3,"P4":4}; queue.sort(key=lambda x:(order.get(x["priority"],99),x["interface_group"],x["normalized_name"] or ""))
 return {"schema":SCHEMA,"status":"completed","source_diff":{"schema":diff.get("schema"),"baseline_board":diff.get("baseline_board"),"custom_board":diff.get("custom_board"),"mapping":diff.get("mapping")},"rules":{"connectivity_authority":"cad_netlist_authoritative","classification_mode":"deterministic_evidence_only","excluded_categories":["no_connect_marker"],"important":"This file prioritizes review only; it does not alter connectivity or mapping."},"summary":{"review_queue":len(queue),"excluded":len(excluded),"by_priority":dict(sorted(Counter(x["priority"] for x in queue).items())),"by_category":dict(sorted(Counter(x["category"] for x in queue).items())),"by_interface_group":dict(sorted(Counter(x["interface_group"] for x in queue).items()))},"review_queue":queue,"excluded":excluded}
