"""Phase 7 — optional LLM narrative (WNC Orion).

Advisory ONLY (README design principle #2). The LLM rewrites the *prose* of the executive
summary from the deterministic numbers the report already computed; it never introduces a
count, verdict, blocker or task that isn't already in the report data. If the key is
missing, the host is unreachable, or the response is empty, the caller keeps the
deterministic default narrative — the report is unchanged offline.
"""
from __future__ import annotations

import json
from typing import Any

try:  # keep optional so the offline pipeline never hard-fails on deps
    import httpx
    from openai import OpenAI
except ImportError:  # pragma: no cover
    httpx = None
    OpenAI = None

try:
    from config import Config
except Exception:  # pragma: no cover
    Config = None

_SYSTEM_PROMPT = (
    "You are a hardware/software co-design assistant writing the executive summary of an "
    "i.MX93 BSP porting report. You are given a JSON digest of results that a deterministic "
    "pipeline already computed. Write 3-5 sentences summarizing the state of the work for a "
    "BSP lead. Rules: use ONLY the numbers and facts in the JSON; do NOT invent counts, "
    "device names, or conclusions; do NOT decide whether any change is safe; if the work is "
    "blocked, say what unblocks it. Return plain prose, no markdown headers."
)


class NarrativeAssistant:
    """Thin, defensive wrapper over the Orion chat-completions endpoint (report prose only)."""

    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.enabled = False
        self._client = None
        if OpenAI is None or httpx is None:
            self.warnings.append("llm_disabled: openai/httpx not installed")
            return
        if Config is None or not getattr(Config, "ORION_API_KEY", None):
            self.warnings.append("llm_disabled: ORION_API_KEY not configured")
            return
        try:
            self._client = OpenAI(
                base_url=Config.ORION_BASE_URL,
                api_key=Config.ORION_API_KEY,
                http_client=httpx.Client(verify=False, timeout=httpx.Timeout(30.0, connect=8.0)),
                max_retries=0,
            )
            self._model = getattr(Config, "TEXT_MODEL", "claude-sonnet-5")
            self.enabled = True
        except Exception as exc:  # pragma: no cover
            self.warnings.append(f"llm_disabled: client init failed: {exc}")

    def summarize(self, report_data: dict[str, Any]) -> str | None:
        """Return an advisory executive-summary string, or None to keep the deterministic one."""
        if not self.enabled or self._client is None:
            return None
        digest = {
            "readiness": report_data.get("readiness"),
            "hardware": {k: report_data.get("hardware", {}).get(k)
                         for k in ("comparability", "components", "nets", "review_queue_total")},
            "system_plan": {k: report_data.get("system_plan", {}).get(k)
                            for k in ("plan_item_count", "actionable_items", "by_actionability")},
            "audit": {k: report_data.get("audit", {}).get(k)
                      for k in ("status", "resolution_source", "by_result", "auditable", "skipped_no_action")},
            "tasks": {k: report_data.get("tasks", {}).get(k) for k in ("total", "by_result", "by_priority")},
            "blockers": report_data.get("blockers", [])[:8],
        }
        user_content = "Report digest (JSON):\n" + json.dumps(digest, ensure_ascii=False)
        try:
            completion = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
            )
            text = (completion.choices[0].message.content or "").strip()
            return text or None
        except Exception as exc:
            self.warnings.append(f"llm_call_failed: {exc}")
            self.enabled = False
            return None
