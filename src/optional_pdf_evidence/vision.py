import base64
import json
from typing import Any

import httpx
from json_repair import repair_json
from openai import OpenAI

from config import Config


def _cfg(name: str, default: Any) -> Any:
    return getattr(Config, name, default)


class LLMVisionParser:
    def __init__(self):
        # 注意：保留原本 WNC/Orion API 初始化方式，不新增 token/employee-id 等參數。
        self.client = OpenAI(
            base_url=Config.ORION_BASE_URL,
            api_key=Config.ORION_API_KEY,
            http_client=httpx.Client(verify=False),
        )

    def _encode_image(self, image_path: str) -> str:
        with open(image_path, "rb") as image_file:
            return base64.b64encode(image_file.read()).decode("utf-8")

    @staticmethod
    def _json_default() -> dict[str, Any]:
        return {"components": [], "nets": [], "power_rails": [], "warnings": []}

    @staticmethod
    def _finish_reason(completion: Any) -> str | None:
        try:
            return completion.choices[0].finish_reason
        except Exception:
            return None

    @staticmethod
    def _usage(completion: Any) -> Any:
        return getattr(completion, "usage", None)

    def _build_map_text(self, elements_map: list[dict], max_rows: int) -> str:
        rows = []
        for e in elements_map[:max_rows]:
            som_id = e.get("som_id", "")
            text = e.get("text", "")
            kind = e.get("kind", "")
            rows.append(f"ID {som_id}: {text} ({kind})")
        if len(elements_map) > max_rows:
            rows.append(f"... truncated {len(elements_map) - max_rows} lower-priority marks ...")
        return "\n".join(rows)

    def _build_prompt(
        self,
        elements_map: list[dict],
        *,
        page_title: str = "Unknown",
        pdf_page: int | None = None,
        section_name: str = "full_page",
        compact: bool = False,
    ) -> str:
        max_rows = int(_cfg("VISION_RETRY_MAX_MAP_ROWS", 60) if compact else _cfg("VISION_MAX_MAP_ROWS", 140))
        map_text = self._build_map_text(elements_map, max_rows=max_rows)

        if compact:
            scope = "Only output high-confidence connections visible in this cropped image. Keep output small."
        else:
            scope = "Trace only clearly visible local connections in this image. Do not infer hidden CAD connectivity."

        return f"""
You are an expert hardware schematic engineer extracting a conservative PDF-derived netlist.

Page: pdf_page_{pdf_page if pdf_page is not None else 'unknown'}
Title: {page_title}
Section: {section_name}

Set-of-Mark mapping:
{map_text}

Rules:
1. Output ONLY strict JSON. No markdown fences.
2. Do NOT invent or rename net names. Use exact visible schematic labels when possible.
3. Do NOT convert IOMUX/configuration/reference table rows into electrical nets.
4. Nets are non-directional. Use "connections" array, not from/to.
5. Use extraction_level:
   - "connection_inferred" only when a visible wire/pin relationship is clear in this image.
   - Do not use "label_only" for LLM traced nets; label-only inventory is added deterministically by code.
6. If a candidate net/component is not visibly supported, omit it rather than guessing.
7. For uncertain visible items, add a warning instead of fabricating connections.
8. {scope}

Return schema:
{{
  "components": [
    {{"ref": "U1A", "value": null, "type": "ic", "source_marks": ["[0]"]}}
  ],
  "nets": [
    {{
      "net_name": "EXACT_VISIBLE_NET_LABEL",
      "connections": [{{"ref": "U1A", "pin": "A1", "pin_name": null, "source_marks": ["[1]"]}}],
      "confidence": 0.75,
      "evidence": "brief visual evidence",
      "extraction_level": "connection_inferred"
    }}
  ],
  "power_rails": [
    {{"name": "VDD_3V3", "voltage": "3.3V", "consumers": [], "source": "visible_label", "source_marks": ["[2]"]}}
  ],
  "warnings": []
}}
""".strip()

    def _call_api(self, prompt: str, base64_image: str) -> Any:
        # 重要：保持原 API 呼叫方式 self.client.chat.completions.create(...)
        return self.client.chat.completions.create(
            model=Config.VISION_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{base64_image}"}},
                    ],
                }
            ],
        )

    def _parse_response(self, response_text: str) -> dict[str, Any]:
        parsed = json.loads(repair_json(response_text))
        if not isinstance(parsed, dict):
            return self._json_default()
        out = self._json_default()
        out.update(parsed)
        out["components"] = out.get("components") or []
        out["nets"] = out.get("nets") or []
        out["power_rails"] = out.get("power_rails") or []
        out["warnings"] = out.get("warnings") or []
        return out

    def parse_to_netlist(
        self,
        image_path: str,
        elements_map: list[dict],
        *,
        page_title: str = "Unknown",
        pdf_page: int | None = None,
        section_name: str = "full_page",
        compact: bool = False,
    ) -> dict[str, Any]:
        """Parse marked schematic image to conservative connection candidates."""
        base64_image = self._encode_image(image_path)
        prompt = self._build_prompt(
            elements_map,
            page_title=page_title,
            pdf_page=pdf_page,
            section_name=section_name,
            compact=compact,
        )

        print(f"  [LLM] 解析 pdf_page_{pdf_page} / {section_name} compact={compact} ...")
        completion = self._call_api(prompt, base64_image)
        message_content = completion.choices[0].message.content
        finish_reason = self._finish_reason(completion)

        if message_content is None:
            warning = f"empty_model_response finish_reason={finish_reason} usage={self._usage(completion)}"
            print(f"⚠️ {warning}")
            out = self._json_default()
            out["warnings"].append(warning)
            return out

        response_text = message_content.strip()
        try:
            out = self._parse_response(response_text)
            if finish_reason == "length":
                out.setdefault("warnings", []).append(f"finish_reason=length usage={self._usage(completion)}")
            return out
        except Exception as e:
            print(f"❌ JSON 解析失敗：{e}")
            print(response_text[:2000])
            out = self._json_default()
            out["warnings"].append(f"json_parse_failed: {e}")
            return out
