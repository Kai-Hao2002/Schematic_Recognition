"""Phase 6: source code audit — System Plan vs Phase 5 effective source resolution.

Implemented: gate + assembly + CLI (M1), identity matching (matchers, M2), classification
authority (gap_analyzer, M3), software-task generation (task_generator, M4), full wiring
(M5). Produces source_code_audit_report.json + software_tasks.json.
"""

from .auditor import Auditor

__all__ = ["Auditor"]
