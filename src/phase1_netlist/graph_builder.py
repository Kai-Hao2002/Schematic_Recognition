"""Build stable hardware-graph-v2 JSON from normalized CAD connectivity."""
from __future__ import annotations
from typing import Any

def build_hardware_graph(normalized: dict[str,Any], board_id:str, *, root_drawing:str|None=None, validation:dict[str,Any]|None=None)->dict[str,Any]:
    components=[]
    for c in normalized.get("components",[]):
        components.append({key:c.get(key) for key in ("refdes","primitive","part_number","value","class","package","pin_signature","assembly_option")}|{"pins":sorted({p.get("pin") for p in c.get("pins",[]) if p.get("pin")}),"sources":["pstxprt","pstchip"]})
    nets=[]
    for n in normalized.get("nets",[]):
        nets.append({"name":n.get("name"),"normalized_name":n.get("normalized_name"),"aliases":sorted(n.get("aliases",[])),"kind":n.get("kind"),"nodes":n.get("nodes",[]),"neighbourhood_fingerprint":n.get("neighbourhood_fingerprint"),"connectivity_source":"pstxnet","connectivity_confidence":1.0})
    warnings=[] if not validation else [f for f in validation.get("findings",[]) if f.get("severity")!="error"]
    return {"schema":"hardware-graph-v2","board":{"id":board_id,"root_drawing":root_drawing},"connectivity_mode":"cad_netlist_authoritative","components":sorted(components,key=lambda x:x["refdes"] or ""),"nets":sorted(nets,key=lambda x:x["normalized_name"] or ""),"warnings":warnings}
