"""Phase 7 — schema constants and envelope helper for the engineering report.

Pure data helpers, no I/O — mirrors phase4/5/6 schemas so the report artifact carries the
README common contract (schema_version / generated_at / tool_version /
execution_context_id / input_artifacts) and a stable, reproducible shape.
"""
from __future__ import annotations

from typing import Any

SCHEMA_VERSION = "1.0"
TOOL_VERSION = "phase7-report-1.0"
ARTIFACT_TYPE = "engineering_report"

STATUS_COMPLETED = "completed"
STATUS_BLOCKED = "blocked"

# Overall readiness of the software-porting work implied by the audit (a report is ALWAYS
# produced; readiness describes what the upstream pipeline currently supports).
READY_ACTIONABLE = "actionable"          # at least one confirmed add/modify/remove/matched
READY_REVIEW = "review_required"         # comparable, but every item needs review
READY_BLOCKED_UPSTREAM = "blocked_upstream"  # missing build artifacts / context; cannot audit


def envelope(*, generated_at: str, execution_context_id: str, input_artifacts: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "tool_version": TOOL_VERSION,
        "execution_context_id": execution_context_id,
        "input_artifacts": input_artifacts,
    }
