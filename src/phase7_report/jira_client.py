"""Phase 7 — Jira export / push for software tasks.

Turns Phase 6 ``software_tasks`` into Jira issue payloads and, by default, writes them to a
``jira_export.json`` dry-run file (the exact issues that WOULD be created). A real REST
push happens ONLY when explicitly requested AND credentials + a project key are present;
otherwise the client degrades to dry-run and records a warning — it never raises and never
requires network access to produce useful output.

Design guardrails (README principles #2, #4):
  * The tool does not decide anything here — it mirrors deterministic tasks into Jira.
  * ``review_required`` tasks are exported as *investigation* issues (status needs_info,
    a distinct label), never as ready-to-implement work, so a reviewer stays in the loop.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from phase3_knowledge.utils import stable_json_dump, utc_now

try:  # optional; dry-run export never needs it
    import httpx
except ImportError:  # pragma: no cover
    httpx = None

try:
    from config import Config
except Exception:  # pragma: no cover
    Config = None

ARTIFACT_TYPE = "jira_export"

# Jira issue type per audit result. actionable work -> Task; review -> Task w/ label (an
# investigation, not ready-to-implement — enforced by the needs_info status + label below).
_ISSUE_TYPE = {"add": "Task", "modify": "Task", "remove": "Task", "review_required": "Task"}
# Coarse priority mapping to Jira's default scheme (Highest/High/Medium/Low/Lowest).
_PRIORITY = {"P1": "High", "P2": "Medium", "P3": "Low", "P4": "Lowest"}


class JiraClient:
    def __init__(
        self,
        *,
        project_key: str | None = None,
        base_url: str | None = None,
        email: str | None = None,
        token: str | None = None,
    ):
        self.project_key = project_key
        self.base_url = (base_url or getattr(Config, "JIRA_BASE_URL", None) or "").rstrip("/")
        self.email = email or getattr(Config, "JIRA_USER_EMAIL", None)
        self.token = token or getattr(Config, "JIRA_API_TOKEN", None)
        self.warnings: list[str] = []

    # ── public entry ─────────────────────────────────────────────────────────

    def run(
        self,
        tasks: list[dict[str, Any]],
        *,
        report_meta: dict[str, Any],
        output_dir: Path,
        push: bool = False,
    ) -> dict[str, Any]:
        issues = self.build_issues(tasks, report_meta)
        export_path = output_dir.resolve() / "jira_export.json"

        pushed, results = 0, []
        mode = "dry_run"
        if push:
            if self.can_push():
                pushed, results = self._push(issues)
                mode = "push"
            else:
                self.warnings.append(
                    "push requested but not possible (missing project key / credentials / httpx); "
                    "wrote dry-run export instead"
                )

        export = {
            "artifact_type": ARTIFACT_TYPE,
            "generated_at": utc_now(),
            "mode": mode,
            "project_key": self.project_key,
            "issue_count": len(issues),
            "pushed_count": pushed,
            "warnings": sorted(set(self.warnings)),
            "issues": issues,
            "push_results": results,
        }
        stable_json_dump(export, export_path)
        return {
            "mode": mode,
            "issue_count": len(issues),
            "pushed_count": pushed,
            "warning_count": len(export["warnings"]),
            "export": str(export_path),
        }

    def can_push(self) -> bool:
        return bool(httpx and self.base_url and self.email and self.token and self.project_key)

    # ── issue construction ─────────────────────────────────────────────────────

    def build_issues(self, tasks: list[dict[str, Any]], report_meta: dict[str, Any]) -> list[dict[str, Any]]:
        return [self._issue(t, report_meta) for t in tasks]

    def _issue(self, task: dict[str, Any], report_meta: dict[str, Any]) -> dict[str, Any]:
        result = task.get("result", "review_required")
        targets = ", ".join(task.get("source_targets", []) or []) or "target source"
        summary = f"[i.MX93 {result}] {task.get('plan_id')} — {targets}"

        labels = [
            "imx93-hwsw", "phase7",
            f"result-{result}", f"priority-{task.get('priority', 'P3')}",
            f"risk-{task.get('risk', 'unknown')}", f"status-{task.get('status', 'todo')}",
        ]
        fields: dict[str, Any] = {
            "summary": summary,
            "description": self._description(task, report_meta),
            "issuetype": {"name": _ISSUE_TYPE.get(result, "Task")},
            "labels": labels,
        }
        if task.get("priority") in _PRIORITY:
            fields["priority"] = {"name": _PRIORITY[task["priority"]]}
        if self.project_key:
            fields["project"] = {"key": self.project_key}

        # Keep the linkage out of the Jira POST body but in the export for traceability.
        return {
            "task_id": task.get("task_id"),
            "plan_id": task.get("plan_id"),
            "audit_id": task.get("audit_id"),
            "fields": fields,
        }

    @staticmethod
    def _description(task: dict[str, Any], report_meta: dict[str, Any]) -> str:
        def block(title: str, items: list[str]) -> list[str]:
            if not items:
                return []
            return [f"h3. {title}"] + [f"* {i}" for i in items] + [""]

        lines: list[str] = [
            f"*Result:* {task.get('result')}  *Priority:* {task.get('priority')}  "
            f"*Risk:* {task.get('risk')}  *Status:* {task.get('status')}",
            "",
            f"*Traceability:* plan {task.get('plan_id')} / audit {task.get('audit_id')} / task {task.get('task_id')}",
            f"*Execution context:* {report_meta.get('execution_context_id', 'missing')}",
            "",
        ]
        lines += block("Preconditions", task.get("preconditions", []))
        lines += block("Implementation steps", task.get("implementation_steps", []))
        lines += block("Verification steps", task.get("verification_steps", []))
        lines += block("Evidence", task.get("evidence_ids", []))
        rollback = task.get("rollback")
        if rollback:
            lines += ["h3. Rollback", rollback, ""]
        lines.append(
            "_Generated by the i.MX93 HW-SW analyzer (Phase 7). Confirm against datasheet/binding "
            "before implementing; review_required issues are investigations, not approved changes._"
        )
        return "\n".join(lines)

    # ── REST push (best-effort, guarded) ────────────────────────────────────────

    def _push(self, issues: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
        url = f"{self.base_url}/rest/api/2/issue"
        auth = httpx.BasicAuth(self.email, self.token)
        pushed, results = 0, []
        with httpx.Client(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
            for issue in issues:
                body = {"fields": issue["fields"]}
                try:
                    resp = client.post(url, json=body, auth=auth)
                    if resp.status_code in (200, 201):
                        key = resp.json().get("key")
                        pushed += 1
                        results.append({"task_id": issue["task_id"], "created": key})
                    else:
                        msg = f"HTTP {resp.status_code}: {resp.text[:200]}"
                        self.warnings.append(f"{issue['task_id']}: {msg}")
                        results.append({"task_id": issue["task_id"], "error": msg})
                except Exception as exc:  # pragma: no cover - network failure path
                    self.warnings.append(f"{issue['task_id']}: {exc!r}")
                    results.append({"task_id": issue["task_id"], "error": repr(exc)})
        return pushed, results
