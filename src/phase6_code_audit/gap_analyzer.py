"""Phase 6 — classification authority.

Turns one plan item + its match/observed material into a final result following the README
§573-593 gate order. This module (not the LLM, not the matcher) decides
matched/add/modify/remove/review_required/blocked, and it only ever downgrades toward
review_required/blocked when a precondition is unmet.

Gate order (each returns early):
  1. plan blocked_until_confirmed (execution context incomplete)         -> blocked
  2. effective resolution unavailable (no build artifact)                -> review_required
  3. baseline_removal_candidate (high bar; needs baseline consumers)     -> review_required
  4. expected identity incomplete (compatible unknown)                   -> review_required
  5. plan not direct_change (requirement not confirmed)                  -> review_required
  6. direct_change & comparable:
       not found                          -> add   (ambiguous compatible-only -> review_required)
       found, status okay, required present -> matched
       found, status!=okay or props missing -> modify
"""
from __future__ import annotations

from typing import Any

from . import matchers, schemas

_EXPECTED_STATUS = "okay"  # an add_node/modify_node plan implies the device should be enabled


def classify(item: dict[str, Any], expected: dict[str, Any], index: matchers.EffectiveIndex) -> dict[str, Any]:
    relevance = item.get("software_relevance")
    actionability = item.get("actionability")
    required = expected.get("required_properties", [])

    # 1. execution context missing entirely (Phase 4 already blocked it).
    if actionability == "blocked_until_confirmed":
        return _verdict(item, schemas.RESULT_BLOCKED,
                        downgrade=["plan blocked_until_confirmed: execution context incomplete"])

    node, basis, candidates = index.match(expected["identity"])
    observed = index.build_observed(node, required)
    if node is None and candidates:
        observed = {"candidate_count": len(candidates), "candidate_paths": sorted(c.get("path", "") for c in candidates)[:8]}
    match_basis = [basis] if node is not None else []

    # 2. no effective config to compare against (README §559-560).
    if not index.available():
        return _verdict(item, schemas.RESULT_REVIEW, observed=observed, match_basis=match_basis,
                        downgrade=["effective source resolution unavailable (no build artifact); cannot confirm against source"])

    # 3. baseline removal is a high-bar conclusion (README §593); default to review.
    if relevance == "baseline_removal_candidate":
        return _verdict(item, schemas.RESULT_REVIEW, observed=observed, match_basis=match_basis,
                        downgrade=["baseline_removal is high-bar; requires baseline consumer analysis (shared .dtsi/overlay/assembly) before remove"],
                        notes=["present in effective source" if node else "absent in effective source"])

    # 4. cannot compare without a usable identity.
    if basis == matchers.NO_IDENTITY:
        return _verdict(item, schemas.RESULT_REVIEW,
                        downgrade=["expected identity incomplete (compatible unknown); cannot match against source"])

    # 5. the requirement itself is not confirmed — observe, but do not conclude matched/add.
    if actionability != "direct_change":
        return _verdict(item, schemas.RESULT_REVIEW, observed=observed, match_basis=match_basis,
                        downgrade=[f"plan actionability '{actionability}': requirement not confirmed"],
                        notes=["entity present in effective source" if node else "entity absent in effective source"])

    # 6. confirmed requirement, comparable effective config -> real verdict.
    if node is None:
        if basis == matchers.BASIS_COMPAT_ONLY:
            return _verdict(item, schemas.RESULT_REVIEW, observed=observed, match_basis=[basis],
                            downgrade=["compatible matches but reg/parent differ; ambiguous — needs review"])
        return _verdict(item, schemas.RESULT_ADD,
                        notes=["confirmed requirement not present in effective source"])

    mismatches: list[str] = []
    if observed.get("effective_status") != _EXPECTED_STATUS:
        mismatches.append(f"effective status '{observed.get('effective_status')}' != expected '{_EXPECTED_STATUS}'")
    if observed.get("missing_required"):
        mismatches.append("missing required properties: " + ", ".join(observed["missing_required"]))
    if mismatches:
        return _verdict(item, schemas.RESULT_MODIFY, observed=observed, match_basis=[basis], notes=mismatches)
    return _verdict(item, schemas.RESULT_MATCHED, observed=observed, match_basis=[basis], confidence="confirmed")


def _verdict(
    item: dict[str, Any],
    result: str,
    *,
    observed: dict[str, Any] | None = None,
    match_basis: list[str] | None = None,
    confidence: str | None = None,
    downgrade: list[str] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    if confidence is None:
        confidence = {schemas.RESULT_MATCHED: "confirmed", schemas.RESULT_BLOCKED: "blocked"}.get(
            result, item.get("evidence_strength", "weak"))
    return {
        "result": result,
        "observed": observed or {},
        "match_basis": match_basis or [],
        "confidence": confidence,
        "downgrade_reasons": downgrade or [],
        "notes": notes or [],
    }
