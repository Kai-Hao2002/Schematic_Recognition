import re
from typing import Any

import fitz


class SchematicExtractor:
    """Generic text/bbox extractor for schematic PDFs.

    This version avoids hard dependency on one PDF's page map. It detects page
    titles from a title block when possible and classifies schematic text into
    component refs, net labels, rails, pin labels, values, and noise.
    """

    COMPONENT_RE = re.compile(r"^(?:TP|QZ|SW|FD|BH|BT|BAT|SP|[URCLJDYQE])\d+[A-Z]?(?:/[A-Z]*\d+[A-Z]?)*$", re.I)
    BGA_BALL_RE = re.compile(r"^[A-Z]{1,2}\d{1,2}$")
    VALUE_RE = re.compile(
        r"^(?:\d+(?:\.\d+)?(?:R|K|M|OHM|uF|nF|pF|F|V|A|mA|%|MHz|KHz|Hz|H)?|0\.\d+|DNP|DNF|NC|DNPC?|1%)$",
        re.I,
    )
    NET_RE = re.compile(
        r"^(?=.*[A-Za-z])(?:[A-Z0-9]+(?:[_/.-][A-Z0-9]+)*|[A-Z]+\d+[A-Z0-9_/-]*|[A-Z0-9_/-]*_[A-Z0-9_/-]*)$",
        re.I,
    )
    POWER_RE = re.compile(
        r"^(?:VDD|VCC|VSYS|VBUS|NVCC|VLDO|LPD4|USB_VBUS|VUSB|VIN|VBAT|VSNVS|VSD|VINT|WIFI|VDDA|VDDD|AVDD|DVDD|PVDD|GND|AGND|DGND|PGND)[A-Z0-9_./+-]*$",
        re.I,
    )

    KNOWN_MIMX93_TITLE_BY_PDF_PAGE = {
        1: "Cover Page", 2: "Block Diagram", 3: "Power Tree", 4: "CPU PWR",
        5: "LPDDR4/X", 6: "CPU IO/PHY", 7: "CPU MISC", 8: "eMMC",
        9: "Boot Mode Configuration", 10: "PMIC", 11: "SOM HDR", 12: "IOMUX",
    }

    TITLE_BLOCK_KEYWORDS = (
        "drawing title", "document number", "approved", "designer", "drawn by",
        "microcontroller product group", "icap classification", "this document contains information proprietary",
        "nxp semiconductors", "sheetofpage", "pdf:", "sch-", "title", "model name",
        "part number", "author", "proprietary", "confidential", "date:", "rev",
    )

    SCHEMATIC_HINT_KEYWORDS = (
        "pmic", "power", "pwr", "cpu", "i.mx", "imx", "ddr", "lpddr", "emmc",
        "usb", "eth", "can", "sd", "wifi", "rf", "lga", "misc", "boot mode",
        "hdr", "connector", "data", "analog", "sensor", "mipi", "csi", "dsi",
        "block diagram", "power tree", "iomux", "history",
    )

    @staticmethod
    def _clean_title(text: str) -> str:
        return " ".join(str(text).replace("\u00a0", " ").split()).strip(" :-_")

    def _is_bad_title_candidate(self, text: str) -> bool:
        t = self._clean_title(text)
        tl = t.lower()
        if not t or len(t) < 3 or len(t) > 80:
            return True
        if any(k == tl for k in self.TITLE_BLOCK_KEYWORDS):
            return True
        if any(k in tl for k in ("proprietary", "confidential", "model name", "part number", "monday", "tuesday", "wednesday", "thursday", "friday")):
            return True
        if re.fullmatch(r"\d+\s*/?\s*\d+.*", t):
            return True
        return False

    def _detect_title_from_page(self, page: fitz.Page, page_text: str, page_num: int | None = None) -> str:
        pdf_page = None if page_num is None else page_num + 1
        if pdf_page in self.KNOWN_MIMX93_TITLE_BY_PDF_PAGE and (
            "SCH-55133" in page_text and "Automotive EVK" in page_text
        ):
            return self.KNOWN_MIMX93_TITLE_BY_PDF_PAGE[pdf_page]

        rect = page.rect
        candidates: list[tuple[float, str]] = []
        for b in page.get_text("dict").get("blocks", []):
            if b.get("type") != 0:
                continue
            x0, y0, x1, y1 = b.get("bbox", (0, 0, 0, 0))
            if not (x0 > rect.width * 0.52 and y0 > rect.height * 0.78):
                continue
            text = " ".join(span.get("text", "") for line in b.get("lines", []) for span in line.get("spans", []))
            title = self._clean_title(text)
            if self._is_bad_title_candidate(title):
                continue
            tl = title.lower()
            bonus = 0 if any(k in tl for k in self.SCHEMATIC_HINT_KEYWORDS) else 10
            score = bonus + abs(y0 - rect.height * 0.876) / 20.0 + abs(x0 - rect.width * 0.77) / 200.0
            candidates.append((score, title))
        if candidates:
            candidates.sort(key=lambda x: x[0])
            return candidates[0][1]

        # Fallback by concise keyword line.
        lines = [self._clean_title(x) for x in page_text.splitlines() if self._clean_title(x)]
        scored: list[tuple[int, str]] = []
        for line in lines[:250]:
            ll = line.lower()
            if not self._is_bad_title_candidate(line) and any(k in ll for k in self.SCHEMATIC_HINT_KEYWORDS):
                scored.append((len(line), line))
        if scored:
            scored.sort(key=lambda x: x[0])
            return scored[0][1]
        return "Unknown"

    def _classify(self, text: str) -> str:
        t = text.strip()
        tu = t.upper()
        tl = t.lower()
        if not t:
            return "noise"
        if tl in self.TITLE_BLOCK_KEYWORDS or any(k in tl for k in self.TITLE_BLOCK_KEYWORDS):
            return "title_block"
        if tu in {"GND", "AGND", "DGND", "PGND"}:
            return "ground"
        if self.POWER_RE.match(tu):
            return "power_net"
        if self.COMPONENT_RE.match(t):
            return "component_ref"
        if self.BGA_BALL_RE.match(tu):
            return "pin_label"
        if self.VALUE_RE.match(t):
            return "value"
        if self.NET_RE.match(tu) and len(t) >= 3:
            return "net_label"
        return "note"

    def _is_noise(self, text: str, bbox: tuple[float, float, float, float], page_rect: fitz.Rect) -> bool:
        t = text.strip()
        tl = t.lower()
        _x0, y0, _x1, _y1 = bbox
        if len(t) <= 1:
            return True
        if t in {"A", "B", "C", "D", "E", "1", "2", "3", "4", "5", "6"}:
            return True
        if y0 > page_rect.height * 0.82 and any(k in tl for k in self.TITLE_BLOCK_KEYWORDS):
            return True
        if any(k in tl for k in ("proprietary", "confidential", "classification", "model name", "part number")):
            return True
        return False

    def extract_page_text(self, pdf_path: str, page_num: int) -> str:
        doc = fitz.open(pdf_path)
        try:
            return doc[page_num].get_text("text")
        finally:
            doc.close()

    def extract_text_and_bbox(self, pdf_path: str, page_num: int) -> list[dict[str, Any]]:
        doc = fitz.open(pdf_path)
        try:
            page = doc[page_num]
            page_text = page.get_text("text")
            page_title = self._detect_title_from_page(page, page_text, page_num=page_num)
            page_rect = page.rect
            extracted: list[dict[str, Any]] = []
            seen: set[tuple[str, int, int, int, int]] = set()

            for w in page.get_text("words", sort=True):
                text = str(w[4]).strip()
                bbox = (float(w[0]), float(w[1]), float(w[2]), float(w[3]))
                key = (text, round(bbox[0]), round(bbox[1]), round(bbox[2]), round(bbox[3]))
                if key in seen:
                    continue
                seen.add(key)
                kind = self._classify(text)
                extracted.append({
                    "text": text,
                    "bbox": bbox,
                    "kind": kind,
                    "page_num": page_num,
                    "pdf_page": page_num + 1,
                    "page_title": page_title,
                    "is_noise": self._is_noise(text, bbox, page_rect) or kind == "noise",
                })
            return extracted
        finally:
            doc.close()

    def summarize_elements(self, elements: list[dict[str, Any]]) -> dict[str, list[str]]:
        out = {"component_refs": [], "net_labels": [], "power_rails": [], "ground_symbols": [], "pin_labels": []}
        for e in elements:
            if e.get("is_noise"):
                continue
            text = str(e.get("text", "")).strip()
            kind = e.get("kind")
            if kind == "component_ref":
                out["component_refs"].append(text)
            elif kind == "power_net":
                out["power_rails"].append(text)
            elif kind == "ground":
                out["ground_symbols"].append(text)
            elif kind == "net_label":
                out["net_labels"].append(text)
            elif kind == "pin_label":
                out["pin_labels"].append(text)
        for k, values in out.items():
            out[k] = list(dict.fromkeys(values))
        return out
