import json
import os
import re
from collections import defaultdict
from typing import Any

import fitz

from config import Config
from src.optional_pdf_evidence.annotator import SetOfMarkAnnotator
from src.optional_pdf_evidence.extractor import SchematicExtractor
from src.optional_pdf_evidence.pdf_router import PDFRouter
from src.optional_pdf_evidence.vision import LLMVisionParser


def _cfg(name: str, default: Any) -> Any:
    return getattr(Config, name, default)


COMPONENT_PREFIX_TYPE = {
    "U": "ic", "R": "resistor", "C": "capacitor", "L": "inductor", "J": "connector",
    "TP": "test_point", "D": "diode", "QZ": "crystal", "Y": "crystal", "Q": "transistor", "SW": "switch",
    "FD": "fiducial", "BH": "mounting_hole", "E": "mechanical_or_test", "BT": "battery",
    "BAT": "battery", "SP": "speaker",
}

COMPONENT_RE = re.compile(r"^(TP|QZ|SW|FD|BH|BT|BAT|SP|[URCLJDYQE])\d+[A-Z]?$", re.I)
PIN_REF_RE = re.compile(r"^(?P<ref>(?:U|R|C|L|TP|J|D|QZ|Y|Q|SW|FD|BH|BT|BAT|SP|E)\d+[A-Z]?)(?:[.](?P<pin>[A-Za-z0-9_/-]+))?$")
POWER_RE = re.compile(r"^(?:VDD|VCC|VSYS|VBUS|NVCC|VLDO|LPD4|USB_VBUS|VUSB|VIN|VBAT|VSNVS|VSD|VINT|WIFI|VDDA|VDDD|AVDD|DVDD|PVDD|GND|AGND|DGND|PGND)[A-Z0-9_./+-]*$", re.I)

# Generic dense-title hints. Page numbers are no longer hard-coded for one PDF.
DENSE_TITLE_KEYWORDS = (
    "CPU", "I.MX", "IMX", "PMIC", "PWR", "POWER", "DDR", "LPDDR", "EMMC",
    "USB", "ETH", "CAN", "SD", "WIFI", "RF", "LGA", "HDR", "CONNECTOR", "DATA",
)


def _component_type(ref: str) -> str:
    m = COMPONENT_RE.match(ref)
    if not m:
        return "other"
    return COMPONENT_PREFIX_TYPE.get(m.group(1).upper(), "other")


def _safe_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _dedupe_dicts(items: list[dict[str, Any]], key_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = tuple(item.get(k) for k in key_fields)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _normalize_component(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    ref = item.get("ref") or item.get("id") or item.get("designator")
    if not ref:
        return None
    ref = str(ref).strip()
    if "/" in ref and not ref.upper().startswith("TP"):
        refs = [x.strip() for x in re.split(r"[/,]", ref) if x.strip()]
        if len(refs) == 1:
            ref = refs[0]
    if not COMPONENT_RE.match(ref):
        return None
    return {
        "ref": ref,
        "value": item.get("value") or item.get("part") or item.get("part_number") or item.get("name"),
        "type": item.get("type") or _component_type(ref),
        "source": item.get("source", "llm"),
        "source_marks": _safe_list(item.get("source_marks")),
    }


def _normalize_connection(conn: Any) -> dict[str, Any] | None:
    if isinstance(conn, dict):
        ref = conn.get("ref")
        pin = conn.get("pin")
        pin_name = conn.get("pin_name")
        raw = conn.get("raw")
        if ref:
            return {
                "ref": str(ref),
                "pin": None if pin is None else str(pin),
                "pin_name": None if pin_name is None else str(pin_name),
                "source_marks": _safe_list(conn.get("source_marks")),
            }
        if raw:
            return {"raw": str(raw)}
        return None
    if isinstance(conn, str):
        s = conn.strip()
        m = PIN_REF_RE.match(s)
        if m:
            return {"ref": m.group("ref"), "pin": m.group("pin"), "pin_name": None, "source_marks": []}
        return {"raw": s}
    return None


def _normalize_net(item: Any, page_text_upper: str = "") -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    name = item.get("net_name") or item.get("name")
    if not name:
        return None
    name = str(name).strip()
    if not name or len(name) < 2:
        return None

    conns: list[Any] = []
    if "connections" in item:
        conns.extend(_safe_list(item.get("connections")))
    else:
        conns.extend(_safe_list(item.get("from")))
        conns.extend(_safe_list(item.get("to")))
    norm_conns = [c for c in (_normalize_connection(c) for c in conns) if c]

    source = item.get("source", "llm")
    if source == "llm" and page_text_upper and name.upper() not in page_text_upper:
        source = "llm_only_review_required"

    extraction_level = item.get("extraction_level")
    if not extraction_level:
        extraction_level = "connection_inferred" if norm_conns else "label_only"

    return {
        "net_name": name,
        "connections": norm_conns,
        "confidence": item.get("confidence", None),
        "evidence": item.get("evidence") or item.get("description"),
        "source": source,
        "extraction_level": extraction_level,
        "source_section": item.get("source_section"),
    }


def _normalize_power_rail(item: Any, page_text_upper: str = "") -> dict[str, Any] | None:
    if isinstance(item, str):
        name = item.strip()
        item = {"name": name}
    if not isinstance(item, dict):
        return None
    name = item.get("name") or item.get("net_name") or item.get("rail")
    if not name:
        return None
    name = str(name).strip()
    if not POWER_RE.match(name):
        return None
    source = item.get("source", "llm")
    if source == "llm" and page_text_upper and name.upper() not in page_text_upper:
        source = "llm_only_review_required"
    return {
        "name": name,
        "voltage": item.get("voltage"),
        "consumers": _safe_list(item.get("consumers")),
        "source": source,
        "source_marks": _safe_list(item.get("source_marks")),
        "source_section": item.get("source_section"),
    }


def _build_deterministic_page(elements: list[dict[str, Any]], page_text_upper: str) -> dict[str, Any]:
    components = []
    label_only_nets = []
    rails = []

    for e in elements:
        if e.get("is_noise"):
            continue
        text = str(e.get("text", "")).strip()
        kind = e.get("kind")
        if kind == "component_ref":
            c = _normalize_component({"ref": text, "source": "extracted_text"})
            if c:
                components.append(c)
        elif kind == "power_net":
            rails.append({"name": text, "voltage": None, "consumers": [], "source": "extracted_text", "source_marks": []})
            label_only_nets.append({
                "net_name": text,
                "connections": [],
                "confidence": None,
                "evidence": "visible_power_label",
                "source": "extracted_text",
                "extraction_level": "label_only",
                "source_section": None,
            })
        elif kind == "ground":
            label_only_nets.append({
                "net_name": text,
                "connections": [],
                "confidence": None,
                "evidence": "visible_ground_label",
                "source": "extracted_text",
                "extraction_level": "label_only",
                "source_section": None,
            })
        elif kind == "net_label":
            label_only_nets.append({
                "net_name": text,
                "connections": [],
                "confidence": None,
                "evidence": "visible_text_label",
                "source": "extracted_text",
                "extraction_level": "label_only",
                "source_section": None,
            })

    return {
        "components": _dedupe_dicts(components, ("ref",)),
        "label_only_nets": _dedupe_dicts(label_only_nets, ("net_name",)),
        "connection_inferred_nets": [],
        "power_rails": _dedupe_dicts(rails, ("name",)),
        "warnings": [],
    }


def _merge_connection_into_label(label_net: dict[str, Any], conn_net: dict[str, Any]) -> dict[str, Any]:
    merged = dict(label_net)
    merged["connections"] = conn_net.get("connections", [])
    merged["confidence"] = conn_net.get("confidence", merged.get("confidence"))
    merged["evidence"] = conn_net.get("evidence", merged.get("evidence"))
    merged["source"] = "extracted_text+llm"
    merged["extraction_level"] = "connection_inferred"
    merged["source_section"] = conn_net.get("source_section")
    return merged


def _merge_page(base: dict[str, Any], llm_sections: list[dict[str, Any]], page_text_upper: str) -> dict[str, Any]:
    components = list(base["components"])
    label_only = {n["net_name"]: n for n in base["label_only_nets"]}
    inferred: dict[str, dict[str, Any]] = {}
    rails = list(base["power_rails"])
    warnings = list(base.get("warnings", []))

    for section in llm_sections:
        section_name = section.get("section_name", "unknown_section")
        result = section.get("result", {})
        for w in result.get("warnings", []) or []:
            warnings.append(f"[{section_name}] {w}")

        for c in result.get("components", []) or []:
            if isinstance(c, dict):
                c = dict(c)
                c.setdefault("source", "llm")
            nc = _normalize_component(c)
            if nc:
                nc["source_section"] = section_name
                components.append(nc)

        for r in result.get("power_rails", []) or []:
            if isinstance(r, dict):
                r = dict(r)
                r.setdefault("source", "llm")
                r.setdefault("source_section", section_name)
            nr = _normalize_power_rail(r, page_text_upper)
            if nr:
                rails.append(nr)

        for n in result.get("nets", []) or []:
            if isinstance(n, dict):
                n = dict(n)
                n.setdefault("source", "llm")
                n.setdefault("source_section", section_name)
            nn = _normalize_net(n, page_text_upper)
            if not nn:
                continue
            name = nn["net_name"]
            if nn["source"] == "llm_only_review_required":
                # Keep it in inferred for visibility but it will also be copied to review report.
                nn["extraction_level"] = nn.get("extraction_level") or "connection_inferred"
                inferred[name] = nn
            elif nn.get("connections"):
                if name in label_only:
                    inferred[name] = _merge_connection_into_label(label_only[name], nn)
                else:
                    # Visible in image but not deterministic text. Keep but require review.
                    nn["source"] = "llm_only_review_required" if name.upper() not in page_text_upper else "extracted_text+llm"
                    inferred[name] = nn
            else:
                # LLM should not add label-only nets; deterministic code handles label inventory.
                if name not in label_only and name.upper() not in page_text_upper:
                    nn["source"] = "llm_only_review_required"
                    inferred[name] = nn

    # Remove labels that now have inferred connections from label_only separated list.
    separated_label_only = [n for name, n in label_only.items() if name not in inferred]
    connection_inferred = list(inferred.values())

    return {
        "components": _dedupe_dicts(components, ("ref",)),
        "label_only_nets": _dedupe_dicts(separated_label_only, ("net_name",)),
        "connection_inferred_nets": _dedupe_dicts(connection_inferred, ("net_name",)),
        # Backward-compatible combined net list, but still explicit extraction_level.
        "nets": _dedupe_dicts(separated_label_only + connection_inferred, ("net_name",)),
        "power_rails": _dedupe_dicts(rails, ("name",)),
        "warnings": list(dict.fromkeys(warnings)),
    }


def _make_grid_sections(page_rect: fitz.Rect, rows: int = 2, cols: int = 2, overlap: float = 18.0) -> list[dict[str, Any]]:
    sections = []
    w = page_rect.width / cols
    h = page_rect.height / rows
    for r in range(rows):
        for c in range(cols):
            x0 = max(page_rect.x0, page_rect.x0 + c * w - overlap)
            y0 = max(page_rect.y0, page_rect.y0 + r * h - overlap)
            x1 = min(page_rect.x1, page_rect.x0 + (c + 1) * w + overlap)
            y1 = min(page_rect.y1, page_rect.y0 + (r + 1) * h + overlap)
            sections.append({"name": f"r{r + 1}c{c + 1}", "clip_rect": (x0, y0, x1, y1)})
    return sections


def _get_page_rect(pdf_path: str, page_num: int) -> fitz.Rect:
    doc = fitz.open(pdf_path)
    try:
        return fitz.Rect(doc[page_num].rect)
    finally:
        doc.close()


def _should_slice(pdf_page: int, title: str, elements_count: int) -> bool:
    """Generic dense-page decision for different schematic PDFs."""
    if not bool(_cfg("ENABLE_DENSE_PAGE_SLICING", True)):
        return False
    threshold = int(_cfg("DENSE_PAGE_ELEMENT_THRESHOLD", 180))
    title_u = (title or "").upper()
    if elements_count >= threshold:
        return True
    if elements_count >= int(_cfg("DENSE_PAGE_TITLE_HINT_THRESHOLD", 90)) and any(k in title_u for k in DENSE_TITLE_KEYWORDS):
        return True
    return False


def _build_review_report(full_netlist: dict[str, Any]) -> dict[str, Any]:
    items = []
    for page_key, page in full_netlist.get("pages", {}).items():
        title = page.get("metadata", {}).get("title")
        for n in page.get("nets", []) or []:
            if n.get("source") == "llm_only_review_required":
                items.append({
                    "page": page_key,
                    "title": title,
                    "kind": "net",
                    "name": n.get("net_name"),
                    "extraction_level": n.get("extraction_level"),
                    "source_section": n.get("source_section"),
                    "confidence": n.get("confidence"),
                    "evidence": n.get("evidence"),
                    "reason": "LLM suggested this item but deterministic PDF text did not confirm exact label on this page; manual review required.",
                })
        for r in page.get("power_rails", []) or []:
            if r.get("source") == "llm_only_review_required":
                items.append({
                    "page": page_key,
                    "title": title,
                    "kind": "power_rail",
                    "name": r.get("name"),
                    "source_section": r.get("source_section"),
                    "voltage": r.get("voltage"),
                    "reason": "LLM suggested this rail but deterministic PDF text did not confirm exact label on this page; manual review required.",
                })
    return {
        "schema": "review-report-1.0",
        "summary": {"review_required_count": len(items)},
        "items": items,
    }


def run_phase1_digitization(pdf_path: str, output_name: str):
    print(f"🚀 開始解析電路圖: {pdf_path}")

    router = PDFRouter()
    page_infos = router.get_page_infos(pdf_path, include_reference_pages=False)
    print(f"✅ 找到 {len(page_infos)} 頁有效電路圖")

    extractor = SchematicExtractor()
    annotator = SetOfMarkAnnotator()
    vision = LLMVisionParser()

    full_netlist: dict[str, Any] = {
        "schema": "3.1-generic-sliced-conservative-pdf-extraction",
        "metadata": {
            "source_pdf": os.path.basename(pdf_path),
            "notes": [
                "Generic router detects schematic pages from title blocks and component density; no fixed page map is required except compatibility fallback for the original MIMX93 EVKB PDF.",
                "Dense pages are parsed by cropped regions to reduce token truncation and improve local connectivity.",
                "label_only_nets and connection_inferred_nets are separated; the combined nets array is kept for backward compatibility.",
                "llm_only_review_required items are exported separately in *_review_report.json.",
                "This is PDF-derived and must be validated against CAD-native netlist before sign-off.",
            ],
        },
        "pages": {},
    }

    for info in page_infos:
        page_num = info.page_num
        pdf_page = info.pdf_page
        page_key = f"pdf_page_{pdf_page:02d}"
        print(f"\n📄 處理 {page_key}: {info.title}")

        elements = extractor.extract_text_and_bbox(pdf_path, page_num)
        page_text_upper = extractor.extract_page_text(pdf_path, page_num).upper()
        base = _build_deterministic_page(elements, page_text_upper)

        sections_to_parse: list[dict[str, Any]] = []
        if _should_slice(pdf_page, info.title, len(elements)):
            rect = _get_page_rect(pdf_path, page_num)
            sections_to_parse = _make_grid_sections(rect, rows=2, cols=2, overlap=float(_cfg("SLICE_OVERLAP_POINTS", 18.0)))
            print(f"  🔪 dense page，切成 {len(sections_to_parse)} 區解析")
        else:
            sections_to_parse = [{"name": "full_page", "clip_rect": None}]

        llm_sections: list[dict[str, Any]] = []
        for sec in sections_to_parse:
            sec_name = sec["name"]
            clip = sec["clip_rect"]
            max_marks = int(_cfg("SLICE_MAX_SOM_MARKS", 70) if clip is not None else _cfg("MAX_SOM_MARKS", 120))
            dpi = int(_cfg("SLICE_RENDER_DPI", 170) if clip is not None else _cfg("RENDER_DPI", 200))

            selected = annotator.filter_elements_for_clip(elements, clip, max_marks=max_marks)
            for idx, item in enumerate(selected):
                item["som_id"] = f"[{idx}]"
            if not selected:
                continue

            img_path = annotator.render_and_mark(
                pdf_path,
                page_num,
                selected,
                clip_rect=clip,
                dpi=dpi,
                max_marks=max_marks,
                suffix=sec_name,
            )
            result = vision.parse_to_netlist(
                img_path,
                selected,
                page_title=info.title,
                pdf_page=pdf_page,
                section_name=sec_name,
                compact=False,
            )

            # If region still hits length/empty problems, retry same region with lower DPI/fewer marks.
            warnings_text = "\n".join(result.get("warnings", []) or [])
            if "empty_model_response" in warnings_text or "finish_reason=length" in warnings_text:
                retry_marks = int(_cfg("RETRY_MAX_SOM_MARKS", 40))
                retry_dpi = int(_cfg("RETRY_RENDER_DPI", 140))
                retry_selected = annotator.filter_elements_for_clip(elements, clip, max_marks=retry_marks)
                for idx, item in enumerate(retry_selected):
                    item["som_id"] = f"[{idx}]"
                retry_img = annotator.render_and_mark(
                    pdf_path,
                    page_num,
                    retry_selected,
                    clip_rect=clip,
                    dpi=retry_dpi,
                    max_marks=retry_marks,
                    suffix=f"{sec_name}_retry",
                )
                retry_result = vision.parse_to_netlist(
                    retry_img,
                    retry_selected,
                    page_title=info.title,
                    pdf_page=pdf_page,
                    section_name=f"{sec_name}_retry_compact",
                    compact=True,
                )
                retry_result.setdefault("warnings", []).append("parsed_from_compact_retry")
                result = retry_result

            llm_sections.append({"section_name": sec_name, "result": result})

        merged = _merge_page(base, llm_sections, page_text_upper)
        merged["metadata"] = {
            "pdf_page": pdf_page,
            "title": info.title,
            "kind": info.kind,
            "router_reason": info.reason,
            "dense_sliced": len(sections_to_parse) > 1,
            "sections": [s["name"] for s in sections_to_parse],
            "label_only_count": len(merged["label_only_nets"]),
            "connection_inferred_count": len(merged["connection_inferred_nets"]),
        }
        full_netlist["pages"][page_key] = merged

        print(
            f"  ✅ {page_key}: comps={len(merged['components'])}, "
            f"label_only={len(merged['label_only_nets'])}, "
            f"connection_inferred={len(merged['connection_inferred_nets'])}, "
            f"rails={len(merged['power_rails'])}"
        )

    os.makedirs(_cfg("OUTPUT_DIR", "outputs"), exist_ok=True)
    output_path = os.path.join(_cfg("OUTPUT_DIR", "outputs"), f"{output_name}_netlist.json")
    review_path = os.path.join(_cfg("OUTPUT_DIR", "outputs"), f"{output_name}_review_report.json")

    review_report = _build_review_report(full_netlist)
    full_netlist["metadata"]["review_report"] = os.path.basename(review_path)
    full_netlist["metadata"]["review_required_count"] = review_report["summary"]["review_required_count"]

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(full_netlist, f, indent=2, ensure_ascii=False)
    with open(review_path, "w", encoding="utf-8") as f:
        json.dump(review_report, f, indent=2, ensure_ascii=False)

    print(f"\n🎉 解析完成！結果已儲存至 {output_path}")
    print(f"📝 Review report 已儲存至 {review_path}")
    return full_netlist


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generic PDF schematic digitization")
    parser.add_argument(
        "pdf",
        nargs="?",
        default=os.path.join(Config.RAW_DIR, "MIMX93-WNC-EVKB.pdf"),
        help="input schematic PDF path",
    )
    parser.add_argument(
        "--output-name",
        "-o",
        default=None,
        help="output base name without _netlist.json",
    )
    args = parser.parse_args()

    pdf_path = args.pdf
    output_name = args.output_name or os.path.splitext(os.path.basename(pdf_path))[0]
    if os.path.exists(pdf_path):
        run_phase1_digitization(pdf_path, output_name)
    else:
        print(f"找不到 PDF：{pdf_path}")
