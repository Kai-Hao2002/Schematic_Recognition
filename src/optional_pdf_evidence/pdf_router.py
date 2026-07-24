import re
from dataclasses import dataclass
from typing import Any

import fitz  # PyMuPDF


@dataclass(frozen=True)
class PageInfo:
    page_num: int          # 0-based PyMuPDF page index
    pdf_page: int          # 1-based physical PDF page number
    title: str
    kind: str              # schematic | reference | cover | block | history | unknown
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_num": self.page_num,
            "pdf_page": self.pdf_page,
            "title": self.title,
            "kind": self.kind,
            "reason": self.reason,
        }


class PDFRouter:
    """Generic schematic-page router.

    This version is designed to support different schematic PDFs, not only one fixed
    MIMX93 EVKB file. It detects page titles from the bottom/right title block,
    skips non-electrical pages, and uses component density only as a fallback.
    """

    COMPONENT_RE = re.compile(r"\b(?:TP|QZ|SW|FD|BH|BT|BAT|SP|[URCLJDYQE])\d+[A-Z]?\b", re.I)

    # Kept only as a compatibility shortcut for the original 12-page NXP PDF.
    KNOWN_MIMX93_TITLE_BY_PDF_PAGE = {
        1: ("Cover Page", "cover"),
        2: ("Block Diagram", "block"),
        3: ("Power Tree", "reference"),
        4: ("CPU PWR", "schematic"),
        5: ("LPDDR4/X", "schematic"),
        6: ("CPU IO/PHY", "schematic"),
        7: ("CPU MISC", "schematic"),
        8: ("eMMC", "schematic"),
        9: ("Boot Mode Configuration", "schematic"),
        10: ("PMIC", "schematic"),
        11: ("SOM HDR", "schematic"),
        12: ("IOMUX", "reference"),
    }

    NON_TITLE_WORDS = {
        "title", "size", "model name", "rev", "date", "sheet", "of", "author",
        "part number", "proprietary", "confidential", "document number", "approved",
        "drawn by", "designer", "classification", "page", "pdf",
    }

    COVER_KEYWORDS = (
        "cover", "table of content", "table of contents", "contents", "index",
        "revision history", "history",
    )
    BLOCK_KEYWORDS = ("block diagram", "blockdiagram", "system block")
    REFERENCE_KEYWORDS = (
        "power tree", "iomux", "pinmux", "pin mux", "configuration table",
        "boot mode configuration table", "reference table",
    )
    SCHEMATIC_HINT_KEYWORDS = (
        "pmic", "power", "pwr", "cpu", "i.mx", "imx", "ddr", "lpddr", "emmc",
        "usb", "eth", "can", "sd", "wifi", "rf", "lga", "misc", "boot mode",
        "hdr", "connector", "data", "analog", "sensor", "mipi", "csi", "dsi",
    )

    def __init__(self):
        self.min_component_refs = 8

    def _looks_like_original_mimx93_evk(self, sample_text: str, page_count: int) -> bool:
        tl = sample_text.lower()
        # Original NXP PDF: 12 pages, sch-55133, I.MX93 Automotive EVK - SOM.
        return page_count == 12 and "sch-55133" in tl and "automotive evk" in tl

    @staticmethod
    def _clean_title(text: str) -> str:
        t = " ".join(str(text).replace("\u00a0", " ").split())
        # Remove duplicated exact repeats caused by PDF flattening.
        parts = t.split()
        if len(parts) >= 4 and len(parts) % 2 == 0:
            half = len(parts) // 2
            if parts[:half] == parts[half:]:
                t = " ".join(parts[:half])
        return t.strip(" :-_")

    def _is_bad_title_candidate(self, text: str) -> bool:
        t = self._clean_title(text)
        tl = t.lower()
        if not t or len(t) < 3:
            return True
        if len(t) > 80:
            return True
        if tl in self.NON_TITLE_WORDS:
            return True
        if any(k == tl for k in self.NON_TITLE_WORDS):
            return True
        if any(k in tl for k in ("proprietary", "confidential", "model name", "part number", "monday", "tuesday", "wednesday", "thursday", "friday")):
            return True
        if re.fullmatch(r"[A-Z]?\d+\s+\d+.*", t):
            return True
        if re.fullmatch(r"[A-Z0-9_.-]{5,}\s+[A-Z]", t):
            return True
        if re.fullmatch(r"\d+\s*/?\s*\d+.*", t):
            return True
        return False

    def _extract_title_from_title_block(self, page: fitz.Page) -> tuple[str, str]:
        """Try to read the title from a bottom/right title block.

        Many schematic PDFs place the sheet title around bottom-right, e.g.
        x > 55% page width, y > 80% page height. This works for many Altium/
        OrCAD/PADS generated PDFs and for the uploaded WNC EVKB schematic.
        """
        rect = page.rect
        candidates: list[tuple[float, str]] = []
        blocks = page.get_text("dict").get("blocks", [])
        for b in blocks:
            if b.get("type") != 0:
                continue
            x0, y0, x1, y1 = b.get("bbox", (0, 0, 0, 0))
            text = " ".join(
                span.get("text", "")
                for line in b.get("lines", [])
                for span in line.get("spans", [])
            )
            title = self._clean_title(text)
            if self._is_bad_title_candidate(title):
                continue

            # Strong title-block region: bottom-right.
            in_title_block = x0 > rect.width * 0.52 and y0 > rect.height * 0.78
            # Also accept bottom-center/right in some templates.
            in_bottom_band = y0 > rect.height * 0.82 and x0 > rect.width * 0.35
            if not (in_title_block or in_bottom_band):
                continue

            tl = title.lower()
            keyword_bonus = 0 if any(k in tl for k in self.SCHEMATIC_HINT_KEYWORDS + self.BLOCK_KEYWORDS + self.REFERENCE_KEYWORDS + self.COVER_KEYWORDS) else 10
            # Prefer text near the row just under the literal "Title" field and near left side of title value cell.
            score = keyword_bonus + abs(y0 - rect.height * 0.876) / 20.0 + abs(x0 - rect.width * 0.77) / 200.0
            candidates.append((score, title))

        if candidates:
            candidates.sort(key=lambda x: x[0])
            return candidates[0][1], "title_block"
        return "Unknown", "no_title_block_title"

    def _extract_title_from_text_keywords(self, text: str) -> tuple[str, str]:
        """Fallback when title block is unavailable."""
        lines = [self._clean_title(x) for x in text.splitlines() if self._clean_title(x)]
        # Prefer concise lines containing schematic title hints.
        scored: list[tuple[int, str]] = []
        for line in lines[:250]:
            ll = line.lower()
            if self._is_bad_title_candidate(line):
                continue
            if any(k in ll for k in self.BLOCK_KEYWORDS + self.REFERENCE_KEYWORDS + self.COVER_KEYWORDS + self.SCHEMATIC_HINT_KEYWORDS):
                score = len(line)
                if any(k in ll for k in self.BLOCK_KEYWORDS + self.REFERENCE_KEYWORDS + self.COVER_KEYWORDS):
                    score -= 20
                scored.append((score, line))
        if scored:
            scored.sort(key=lambda x: x[0])
            return scored[0][1], "keyword_fallback"
        return "Unknown", "no_keyword_title"

    def _classify_title(self, title: str, text: str, comp_count: int) -> tuple[str, str]:
        tl = title.lower()
        all_text = text.lower()

        if any(k in tl for k in self.COVER_KEYWORDS):
            return "cover", "cover_or_history_title"
        if any(k in tl for k in self.BLOCK_KEYWORDS):
            return "block", "block_diagram_title"
        if any(k in tl for k in self.REFERENCE_KEYWORDS):
            return "reference", "reference_title"

        # A cover/TOC page may list many schematic titles; avoid treating it as schematic.
        if any(k in all_text[:2500] for k in ("table of content", "table of contents", "revision history")):
            return "cover", "toc_or_revision_text"

        if title != "Unknown" and any(k in tl for k in self.SCHEMATIC_HINT_KEYWORDS):
            return "schematic", "schematic_title_hint"
        if comp_count >= self.min_component_refs:
            return "schematic", f"component_density={comp_count}"
        return "unknown", f"not_enough_evidence; component_refs={comp_count}"

    def inspect_pages(self, pdf_path: str) -> list[PageInfo]:
        """Return all pages, including skipped pages, for an auditable manifest."""
        infos: list[PageInfo] = []
        doc = fitz.open(pdf_path)
        try:
            sample = "\n".join(doc[i].get_text("text")[:2500] for i in range(min(3, len(doc))))
            use_original_map = self._looks_like_original_mimx93_evk(sample, len(doc))
            for page_num in range(len(doc)):
                pdf_page = page_num + 1
                page = doc[page_num]
                text = page.get_text("text")
                comp_count = len(set(self.COMPONENT_RE.findall(text)))
                if use_original_map and pdf_page in self.KNOWN_MIMX93_TITLE_BY_PDF_PAGE:
                    title, kind = self.KNOWN_MIMX93_TITLE_BY_PDF_PAGE[pdf_page]
                    title_reason = class_reason = "known_original_mimx93_map"
                else:
                    title, title_reason = self._extract_title_from_title_block(page)
                    if title == "Unknown":
                        title, title_reason = self._extract_title_from_text_keywords(text)
                    kind, class_reason = self._classify_title(title, text, comp_count)
                infos.append(PageInfo(page_num, pdf_page, title, kind,
                                      f"{title_reason}; {class_reason}; component_refs={comp_count}"))
        finally:
            doc.close()
        return infos

    def get_page_infos(self, pdf_path: str, include_reference_pages: bool = False) -> list[PageInfo]:
        return [
            info for info in self.inspect_pages(pdf_path)
            if info.kind == "schematic" or (include_reference_pages and info.kind == "reference")
        ]

    def get_schematic_pages(self, pdf_path: str) -> list[int]:
        return [p.page_num for p in self.get_page_infos(pdf_path, include_reference_pages=False)]

    def get_page_metadata_map(self, pdf_path: str, include_reference_pages: bool = False) -> dict[int, dict[str, Any]]:
        return {
            p.page_num: {
                "pdf_page": p.pdf_page,
                "title": p.title,
                "kind": p.kind,
                "router_reason": p.reason,
            }
            for p in self.get_page_infos(pdf_path, include_reference_pages=include_reference_pages)
        }
