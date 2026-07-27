"""Phase 5 — schema constants and the shared artifact envelope.

Pure data helpers, no I/O — mirrors ``phase4_system_plan/schemas.py`` so both Phase 5
artifacts (``source_code_inventory`` + ``source_resolution_graph``) carry the README
common contract fields in a stable, reproducible shape.
"""
from __future__ import annotations

from typing import Any

SCHEMA_VERSION = "1.0"
TOOL_VERSION = "phase5-source-scan-1.0"

ARTIFACT_TYPE = "source_code_inventory"
RESOLUTION_ARTIFACT_TYPE = "source_resolution_graph"

# README §552-553 — the load-bearing role tag.
ROLE_AUDIT_TARGET = "audit_target"  # WNC board: the sole entity Phase 6 judges.
ROLE_REFERENCE = "reference"        # baseline: porting template / removal ground truth only.

# resolution_source values for source_resolution_graph (how the effective layer was derived).
RESOLUTION_DTB_DECOMPILE = "dtb_decompile"  # ground truth: dtc -I dtb -O dts on a built .dtb
RESOLUTION_SOURCE_PARSE = "source_parse"    # fallback: parsed from source (weaker)
RESOLUTION_UNAVAILABLE = "unavailable"      # no build artifact -> all nodes incomplete_resolution

# Status literals for the artifact envelope.
STATUS_COMPLETED = "completed"
STATUS_NOT_IMPLEMENTED = "not_implemented"
STATUS_BLOCKED = "blocked"


def envelope(
    *,
    generated_at: str,
    execution_context_id: str,
    input_artifacts: list[dict[str, str]],
) -> dict[str, Any]:
    """README common contract fields shared by both Phase 5 artifacts.

    Source trees are identified by git provenance (see ``provenance.py``) rather than
    by file hash, so ``input_artifacts`` typically stays empty here; the per-root git
    commit recorded in ``data`` is the reproducibility anchor.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "tool_version": TOOL_VERSION,
        "execution_context_id": execution_context_id,
        "input_artifacts": input_artifacts,
    }
