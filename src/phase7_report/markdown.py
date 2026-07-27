"""Phase 7 — Markdown rendering of the engineering report.

Pure formatting: turns the report dict built by ``ReportWriter.build()`` into a
human-readable ``engineering_report.md``. No new conclusions are computed here — every
number and verdict already exists in the report ``data``.
"""
from __future__ import annotations

from typing import Any

# Cap the inline task / trace tables so the document stays readable; the full data lives in
# engineering_report.json + software_tasks.json. Overflow is stated, never silently dropped.
_TASK_TABLE_LIMIT = 50
_PRIORITY_ORDER = {"P1": 0, "P2": 1, "P3": 2, "P4": 3}

_READINESS_BANNER = {
    "actionable": "✅ ACTIONABLE — confirmed software tasks are available.",
    "review_required": "🟡 REVIEW REQUIRED — comparable, but every item needs engineer confirmation.",
    "blocked_upstream": "⛔ BLOCKED UPSTREAM — the audit cannot conclude until build artifacts / execution context are provided.",
}


def render(report: dict[str, Any]) -> str:
    data = report.get("data", {})
    lines: list[str] = []
    _header(lines, report, data)
    _pipeline(lines, data.get("pipeline", []))
    _hardware(lines, data.get("hardware", {}))
    _knowledge(lines, data.get("knowledge", {}))
    _system_plan(lines, data.get("system_plan", {}))
    _source(lines, data.get("source", {}))
    _audit(lines, data.get("audit", {}))
    _blockers(lines, data.get("blockers", []))
    _tasks(lines, data.get("tasks", {}))
    _traceability(lines, data.get("traceability", {}))
    return "\n".join(lines) + "\n"


# ── sections ───────────────────────────────────────────────────────────────────

def _header(lines: list[str], report: dict[str, Any], data: dict[str, Any]) -> None:
    readiness = data.get("readiness", "unknown")
    lines += [
        "# i.MX93 HW-SW Co-Design — Engineering Report",
        "",
        f"- **Generated:** {report.get('generated_at', '?')}",
        f"- **Tool:** {report.get('tool_version', '?')}",
        f"- **Execution context:** `{report.get('execution_context_id', 'missing')}`",
        f"- **Readiness:** {readiness}",
        "",
        f"> {_READINESS_BANNER.get(readiness, readiness)}",
        "",
        "## Executive summary",
        "",
        data.get("narrative", "").strip() or "_No narrative available._",
        "",
    ]


def _pipeline(lines: list[str], rows: list[dict[str, Any]]) -> None:
    lines += ["## Pipeline status", "", "| Phase | Artifact | Available | Status |", "|---|---|---|---|"]
    for r in rows:
        avail = "yes" if r.get("available") else "no"
        status = r.get("status") if r.get("available") else (r.get("note") or "—")
        lines.append(f"| {r.get('phase')} | `{r.get('artifact')}` | {avail} | {status} |")
    lines.append("")


def _hardware(lines: list[str], hw: dict[str, Any]) -> None:
    lines += ["## Hardware diff (Phase 2)", ""]
    if not hw.get("available"):
        lines += [f"_{hw.get('reason', 'not available')}._", ""]
        return
    comp = hw.get("comparability", {}) or {}
    lines.append(f"- **Comparability:** {comp.get('status', '?')} — {comp.get('reason', '')}")
    lines.append(f"- **Components:** {_countstr(hw.get('components', {}))} (matched {hw.get('matched_components')})")
    lines.append(f"- **Nets:** {_countstr(hw.get('nets', {}))}")
    lines.append(f"- **Review queue:** {hw.get('review_queue_total')} items")
    lines += ["", _dict_table("Review priority", hw.get("review_by_priority", {})),
              "", _dict_table("Interface group", hw.get("review_by_interface_group", {})), ""]


def _knowledge(lines: list[str], kn: dict[str, Any]) -> None:
    lines += ["## Knowledge index (Phase 3)", ""]
    if not kn.get("available"):
        lines += [f"_{kn.get('reason', 'not available')}._", ""]
        return
    lines += [
        f"- **Status:** {kn.get('status')}",
        f"- **Documents:** {kn.get('document_count')} — **Evidence:** {kn.get('evidence_count')}",
        f"- **Warnings:** {kn.get('warning_count')} — **Errors:** {kn.get('error_count')}",
        "", _dict_table("Version status", kn.get("version_status_counts", {})), "",
    ]


def _system_plan(lines: list[str], sp: dict[str, Any]) -> None:
    lines += ["## System plan (Phase 4)", ""]
    if not sp.get("available"):
        lines += [f"_{sp.get('reason', 'not available')}._", ""]
        return
    lines += [
        f"- **Status:** {sp.get('status')} — **Plan items:** {sp.get('plan_item_count')} "
        f"(**actionable:** {sp.get('actionable_items')})",
        "", _dict_table("Actionability", sp.get("by_actionability", {})),
        "", _dict_table("Software relevance", sp.get("by_software_relevance", {})),
        "", _dict_table("Evidence strength", sp.get("by_evidence_strength", {})), "",
    ]


def _source(lines: list[str], src: dict[str, Any]) -> None:
    lines += ["## Source scan (Phase 5)", ""]
    if not src.get("available"):
        lines += [f"_{src.get('reason', 'not available')}._", ""]
        return
    lines += [
        f"- **Inventory present:** {src.get('inventory_present')} — **Resolution present:** {src.get('resolution_present')}",
        f"- **Resolution source:** {src.get('resolution_source')}",
        f"- **Board target:** {src.get('board_target')}",
        "",
    ]


def _audit(lines: list[str], au: dict[str, Any]) -> None:
    lines += ["## Source code audit (Phase 6)", ""]
    if not au.get("available"):
        lines += [f"_{au.get('reason', 'not available')}._", ""]
        return
    scope = au.get("comparison_scope", {}) or {}
    lines += [
        f"- **Status:** {au.get('status')} — **Resolution source:** {au.get('resolution_source')}",
        f"- **Board:** {scope.get('board_target')} — **Kernel commit:** {scope.get('kernel_commit')} "
        f"— **Defconfig:** {scope.get('kernel_defconfig')}",
        f"- **Plan items:** {au.get('plan_item_count')} — **Auditable:** {au.get('auditable')} "
        f"— **Skipped (no_action):** {au.get('skipped_no_action')}",
        "", _dict_table("Result", au.get("by_result", {})), "",
    ]


def _blockers(lines: list[str], blockers: list[str]) -> None:
    lines += ["## Blockers", ""]
    if not blockers:
        lines += ["_None — the pipeline has everything it needs._", ""]
        return
    lines += [f"{i}. {b}" for i, b in enumerate(blockers, 1)]
    lines.append("")


def _tasks(lines: list[str], tasks: dict[str, Any]) -> None:
    lines += ["## Software tasks (Phase 6)", ""]
    items = tasks.get("items", [])
    if not items:
        lines += ["_No software tasks generated — nothing actionable at this stage._", ""]
        return
    lines.append(
        f"- **Total:** {tasks.get('total')} — by priority {tasks.get('by_priority', {})} "
        f"— by result {tasks.get('by_result', {})} — by status {tasks.get('by_status', {})}"
    )
    lines += ["", "| Task | Result | Prio | Risk | Status | Source targets |", "|---|---|---|---|---|---|"]
    ordered = sorted(items, key=lambda t: (_PRIORITY_ORDER.get(t.get("priority"), 9), t.get("task_id") or ""))
    for t in ordered[:_TASK_TABLE_LIMIT]:
        targets = ", ".join(t.get("source_targets", []) or []) or "—"
        lines.append(
            f"| `{t.get('task_id')}` | {t.get('result')} | {t.get('priority')} | "
            f"{t.get('risk')} | {t.get('status')} | {targets} |"
        )
    if len(ordered) > _TASK_TABLE_LIMIT:
        lines.append(f"\n_+{len(ordered) - _TASK_TABLE_LIMIT} more tasks — see `software_tasks.json`._")
    lines.append("")


def _traceability(lines: list[str], trace: dict[str, Any]) -> None:
    sample = trace.get("sample", [])
    lines += ["## Traceability (hardware → plan → audit → task)", "",
              f"{trace.get('total_chained', 0)} plan items reached the audit; showing {len(sample)}.", ""]
    if not sample:
        lines.append("")
        return
    lines += ["| Hardware change | Plan | Audit | Result | Task |", "|---|---|---|---|---|"]
    for c in sample:
        hw = ", ".join(c.get("hardware_change_ids", []) or []) or "—"
        lines.append(
            f"| {hw} | `{c.get('plan_id')}` | `{c.get('audit_id')}` | "
            f"{c.get('result')} | {c.get('task_id') or '—'} |"
        )
    lines.append("")


# ── helpers ──────────────────────────────────────────────────────────────────

def _countstr(counts: dict[str, Any]) -> str:
    if not counts:
        return "—"
    return ", ".join(f"{k} {v}" for k, v in counts.items())


def _dict_table(title: str, counts: dict[str, Any]) -> str:
    if not counts:
        return f"**{title}:** —"
    rows = " ".join(f"`{k}`={v}" for k, v in sorted(counts.items()))
    return f"**{title}:** {rows}"
