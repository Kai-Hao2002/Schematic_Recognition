"""Phase 7: engineering report — consolidates the whole pipeline into a machine report
(engineering_report.json), a human report (engineering_report.md, M2), and an optional
Jira export/push (M3).

Reporting only: it rolls up the deterministic summaries each phase already produced and
links them by id. It never re-derives a conclusion, and any LLM use is narrative-only
(README design principle #2).
"""

from .jira_client import JiraClient
from .report_writer import ReportWriter

__all__ = ["ReportWriter", "JiraClient"]
