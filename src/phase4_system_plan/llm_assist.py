"""Phase 4 — optional LLM assist layer (WNC Orion).

Advisory ONLY. Per README design principle #2 the LLM never decides actionability,
never overrides connectivity, and never upgrades a plan item. It produces a
human-readable rationale and a *suggested* proposed_change draft, both tagged
`llm_suggested`, that a reviewer / the deterministic validator can accept or ignore.

Degrades gracefully: if the API key is missing or the Orion host is unreachable,
every call returns None and records a warning, so the deterministic pipeline runs
unchanged offline.
"""
from __future__ import annotations

import json
from typing import Any

try:  # keep import optional so the offline pipeline never hard-fails on deps
    import httpx
    from openai import OpenAI
except ImportError:  # pragma: no cover
    httpx = None
    OpenAI = None

try:
    from json_repair import repair_json
except ImportError:  # pragma: no cover
    repair_json = None

try:
    from config import Config
except Exception:  # pragma: no cover - config import should normally succeed
    Config = None


_SYSTEM_PROMPT = (
    "You are a hardware/software co-design assistant helping port a Linux BSP for an "
    "i.MX93 custom board. You are given a single hardware difference and its evidence. "
    "You do NOT decide whether a change is safe to apply and you do NOT invent netlist "
    "connectivity. You only (1) explain in one or two sentences what software area this "
    "hardware change likely affects, and (2) draft a best-effort device-tree/Kconfig "
    "change that a BSP engineer would still have to verify. Be conservative; if unsure, "
    "say so and leave fields as 'unknown'."
)


class LLMAssistant:
    """Thin, defensive wrapper over the Orion chat-completions endpoint."""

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
            # Orion convention (matches src/optional_pdf_evidence/vision.py), but with a
            # bounded timeout and no retries so an unreachable host degrades fast instead
            # of blocking the whole run on the SDK's long default timeout.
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

    def _chat(self, user_content: str) -> str | None:
        if not self.enabled or self._client is None:
            return None
        try:
            completion = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
            )
            return completion.choices[0].message.content
        except Exception as exc:
            self.warnings.append(f"llm_call_failed: {exc}")
            self.enabled = False  # stop hammering an unreachable host
            return None

    def assist(self, candidate: dict[str, Any], evidence_texts: list[str]) -> dict[str, Any] | None:
        """Return an advisory {rationale, suggested_proposed_change, source:'llm_suggested'} or None."""
        if not self.enabled or candidate["software_relevance"] == "no_software_action":
            return None
        payload = {
            "hardware_change": {
                "kind": candidate["kind"],
                "key": candidate["key"],
                "diff_status": candidate["diff_status"],
                "interface_group": candidate["interface_group"],
                "software_relevance": candidate["software_relevance"],
                "current_proposed_change": candidate["proposed_change"],
            },
            "evidence_excerpts": evidence_texts[:6],
        }
        user_content = (
            "Hardware difference and evidence (JSON):\n"
            + json.dumps(payload, ensure_ascii=False)
            + "\n\nReturn ONLY strict JSON: "
            + '{"rationale": "...", "suggested_proposed_change": {"operation": "...", '
            + '"target_scope": "...", "identity": {"compatible": "...", "parent_bus": "...", "reg": "..."}, '
            + '"required_properties": ["..."]}}'
        )
        raw = self._chat(user_content)
        if not raw:
            return None
        parsed = self._parse_json(raw)
        if parsed is None:
            self.warnings.append(f"llm_unparseable_response for {candidate['key']}")
            return None
        return {
            "source": "llm_suggested",
            "model": self._model,
            "rationale": parsed.get("rationale", ""),
            "suggested_proposed_change": parsed.get("suggested_proposed_change", {}),
        }

    @staticmethod
    def _parse_json(text: str) -> dict[str, Any] | None:
        text = text.strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text[text.find("{"):] if "{" in text else text
        try:
            return json.loads(text)
        except Exception:
            if repair_json is not None:
                try:
                    return json.loads(repair_json(text))
                except Exception:
                    return None
            return None
