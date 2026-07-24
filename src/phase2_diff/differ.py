"""Public Phase 2 façade."""
from __future__ import annotations
from typing import Any
from .graph_differ import diff_graphs
from .mapping import validate_mapping

def create_hardware_diff(baseline_graph: dict[str, Any], custom_graph: dict[str, Any], *, mapping: dict[str, Any] | None = None) -> dict[str, Any]:
    if baseline_graph.get("schema") != "hardware-graph-v2" or custom_graph.get("schema") != "hardware-graph-v2":
        return {"schema":"hardware-graph-diff-v1","status":"blocked","blocked_reasons":["Expected hardware-graph-v2 inputs."]}
    mapping_validation=validate_mapping(mapping,baseline_graph,custom_graph)
    if mapping_validation.get("status") == "failed":
        return {"schema":"hardware-graph-diff-v1","status":"blocked","blocked_reasons":["Board mapping validation failed."],"mapping_validation":mapping_validation}
    report=diff_graphs(baseline_graph, custom_graph, mapping=mapping)
    report["mapping_validation"]=mapping_validation
    return report
