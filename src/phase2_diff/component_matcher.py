"""Deterministic, evidence-preserving component matching for hardware graphs."""
from __future__ import annotations
from collections import defaultdict
from typing import Any
from .mapping import confirmed_component_mappings

IGNORE_NET_KINDS = {"ground_net", "power_net", "unnamed_local_net", "no_connect_marker"}

def _component_nets(graph: dict[str, Any]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for net in graph.get("nets", []):
        if net.get("kind") in IGNORE_NET_KINDS:
            continue
        name = net.get("normalized_name")
        if not name:
            continue
        for node in net.get("nodes", []):
            if node.get("refdes"):
                result[node["refdes"]].add(name)
    return result

def _value(component: dict[str, Any], key: str) -> str | None:
    value = component.get(key)
    return str(value).upper().strip() if value is not None and str(value).strip() else None

def _score(base: dict[str, Any], custom: dict[str, Any], base_nets: set[str], custom_nets: set[str]) -> tuple[float, list[dict[str, Any]]]:
    """Return a conservative score and individual evidence, each reproducible."""
    evidence: list[dict[str, Any]] = []
    score = 0.0
    if base.get("refdes") == custom.get("refdes"):
        score += 0.55; evidence.append({"signal":"same_refdes", "weight":0.55, "value":base.get("refdes")})
    for key, weight in (("part_number",0.25), ("primitive",0.20), ("value",0.10), ("package",0.10)):
        left, right = _value(base,key), _value(custom,key)
        if left and right and left == right:
            score += weight; evidence.append({"signal":f"same_{key}","weight":weight,"value":left})
    left_pins, right_pins = set(base.get("pins",[])), set(custom.get("pins",[]))
    if left_pins and left_pins == right_pins:
        score += 0.10; evidence.append({"signal":"same_pin_set","weight":0.10,"value":sorted(left_pins)})
    elif len(left_pins) == len(right_pins) and left_pins:
        score += 0.04; evidence.append({"signal":"same_pin_count","weight":0.04,"value":len(left_pins)})
    union = base_nets | custom_nets
    if union:
        jaccard = len(base_nets & custom_nets) / len(union)
        if jaccard:
            weight = round(0.35 * jaccard, 6); score += weight
            evidence.append({"signal":"signal_net_jaccard","weight":weight,"shared_nets":sorted(base_nets & custom_nets),"jaccard":round(jaccard,6)})
    return min(round(score,6),1.0), evidence

def match_components(baseline_graph: dict[str, Any], custom_graph: dict[str, Any], *, mapping: dict[str, Any] | None = None, minimum_score: float = 0.55, ambiguity_margin: float = 0.08) -> dict[str, Any]:
    """One-to-one matching; ambiguous candidates intentionally remain unmatched.

    The function never treats a reference designator as the sole cross-board identity
    unless it is also supported by at least one metadata/topology signal.
    """
    baseline = sorted(baseline_graph.get("components", []), key=lambda x:x.get("refdes", ""))
    custom = sorted(custom_graph.get("components", []), key=lambda x:x.get("refdes", ""))
    baseline_refs={x.get("refdes") for x in baseline}; custom_refs={x.get("refdes") for x in custom}
    # Mapping validation is performed by differ/run_diff. Ignore invalid/stale mappings
    # defensively when this function is called directly.
    explicit=[]; used_base=set(); used_custom=set()
    for item in confirmed_component_mappings(mapping):
        b,c=item["baseline_refdes"],item["custom_refdes"]
        if b not in baseline_refs or c not in custom_refs or b in used_base or c in used_custom: continue
        explicit.append({"baseline_refdes":b,"custom_refdes":c,"score":1.0,"confidence":"confirmed","match_type":"explicit_mapping","evidence":[{"signal":"board_mapping","weight":1.0,"category":item.get("category"),"match_basis":item.get("match_basis",[]),"mapping_evidence":item.get("evidence",{})}]})
        used_base.add(b); used_custom.add(c)
    b_nets, c_nets = _component_nets(baseline_graph), _component_nets(custom_graph)
    candidates: list[dict[str, Any]] = []
    for b in baseline:
        if b.get("refdes") in used_base: continue
        for c in custom:
            if c.get("refdes") in used_custom: continue
            score, evidence = _score(b,c,b_nets.get(b.get("refdes"),set()),c_nets.get(c.get("refdes"),set()))
            if score >= minimum_score:
                candidates.append({"baseline_refdes":b.get("refdes"),"custom_refdes":c.get("refdes"),"score":score,"evidence":evidence})
    candidates.sort(key=lambda x:(-x["score"],x["baseline_refdes"] or "",x["custom_refdes"] or ""))
    by_base: dict[str,list[dict[str,Any]]] = defaultdict(list); by_custom: dict[str,list[dict[str,Any]]] = defaultdict(list)
    for candidate in candidates: by_base[candidate["baseline_refdes"]].append(candidate); by_custom[candidate["custom_refdes"]].append(candidate)
    accepted=list(explicit); ambiguous=[]
    for candidate in candidates:
        b, c = candidate["baseline_refdes"], candidate["custom_refdes"]
        if b in used_base or c in used_custom: continue
        b_scores=by_base[b]; c_scores=by_custom[c]
        second_b=b_scores[1]["score"] if len(b_scores)>1 else None
        second_c=c_scores[1]["score"] if len(c_scores)>1 else None
        # A candidate must clearly win for both endpoints to prevent matching many
        # identical capacitors/resistors solely by generic metadata.
        if (second_b is not None and candidate["score"]-second_b < ambiguity_margin) or (second_c is not None and candidate["score"]-second_c < ambiguity_margin):
            ambiguous.append(candidate); continue
        confidence="high" if candidate["score"] >= .80 else "medium"
        accepted.append({**candidate,"confidence":confidence,"match_type":"same_refdes" if any(e["signal"]=="same_refdes" for e in candidate["evidence"]) else "renumbering_suspected"})
        used_base.add(b); used_custom.add(c)
    return {"schema":"component-match-v1","parameters":{"minimum_score":minimum_score,"ambiguity_margin":ambiguity_margin},"matches":accepted,
            "unmatched_baseline":sorted(c.get("refdes") for c in baseline if c.get("refdes") not in used_base),
            "unmatched_custom":sorted(c.get("refdes") for c in custom if c.get("refdes") not in used_custom),
            "ambiguous_candidates":ambiguous, "explicit_mapping_count":len(explicit)}
