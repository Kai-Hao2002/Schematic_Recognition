from __future__ import annotations
import argparse,json,sys
from pathlib import Path
from src.phase1_netlist.input_manifest import build_input_manifest
from src.phase1_netlist.pst_parser import parse_pst_bundle
from src.phase1_netlist.netlist_normalizer import normalize_netlist
from src.phase1_netlist.netlist_validator import validate_netlist
from src.phase1_netlist.graph_builder import build_hardware_graph

def dump(path:Path,data:dict)->None: path.parent.mkdir(parents=True,exist_ok=True); path.write_text(json.dumps(data,ensure_ascii=False,indent=2,sort_keys=True)+"\n",encoding="utf-8")
def main()->int:
 p=argparse.ArgumentParser(description="Build manifest, validation report and hardware graph from PST files.")
 p.add_argument("--netlist-dir",required=True); p.add_argument("--board-id",required=True); p.add_argument("--output-name",required=True); p.add_argument("--output-dir",default="data/output")
 a=p.parse_args(); out=Path(a.output_dir)
 manifest=build_input_manifest(a.netlist_dir,a.board_id,output_path=out/f"{a.output_name}_input_manifest.json")
 parsed=parse_pst_bundle(a.netlist_dir); normalized=normalize_netlist(parsed); validation=validate_netlist(normalized)
 dump(out/f"{a.output_name}_validation_report.json",validation); dump(out/f"{a.output_name}_hardware_graph.json",build_hardware_graph(normalized,a.board_id,root_drawing=manifest["board"]["root_drawing"],validation=validation))
 print(json.dumps({"status":validation["status"],"output_dir":str(out)},ensure_ascii=False)); return 1 if validation["status"]=="failed" else 0
if __name__=="__main__": sys.exit(main())
