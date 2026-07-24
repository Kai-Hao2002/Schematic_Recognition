import os
import re
from typing import Any

import fitz
from config import Config


def _cfg(name: str, default: Any) -> Any:
    return getattr(Config, name, default)


class SetOfMarkAnnotator:
    """Render PDF page/region and draw Set-of-Mark boxes.

    Backward compatible:
      render_and_mark(pdf_path, page_num, elements) -> image_path

    New capabilities:
      - clip_rect: render only a page region for dense schematic pages
      - dpi: lower DPI for compact retry
      - max_marks: cap SOM count to reduce token usage
    """

    IMPORTANT_KINDS = {
        "component_ref": 0,
        "power_net": 1,
        "ground": 2,
        "net_label": 3,
        "pin_label": 4,
        "value": 5,
        "note": 6,
    }

    def _ensure_dir(self) -> None:
        os.makedirs(_cfg("INTERIM_DIR", "interim"), exist_ok=True)

    @staticmethod
    def _intersects(rect: fitz.Rect, clip: fitz.Rect | None) -> bool:
        if clip is None:
            return True
        return rect.intersects(clip)

    @staticmethod
    def _clip_bbox_to_region(rect: fitz.Rect, clip: fitz.Rect | None) -> fitz.Rect:
        if clip is None:
            return rect
        return rect & clip

    def _rank_elements(self, elements: list[dict]) -> list[dict]:
        def score(e: dict) -> tuple[int, float, float]:
            kind = e.get("kind", "note")
            bbox = e.get("bbox", (0, 0, 0, 0))
            area = max(0.0, float(bbox[2]) - float(bbox[0])) * max(0.0, float(bbox[3]) - float(bbox[1]))
            y = float(bbox[1]) if len(bbox) >= 2 else 0.0
            return (self.IMPORTANT_KINDS.get(kind, 9), -area, y)

        filtered = [e for e in elements if not e.get("is_noise")]
        return sorted(filtered, key=score)

    def filter_elements_for_clip(
        self,
        elements: list[dict],
        clip_rect: tuple[float, float, float, float] | fitz.Rect | None = None,
        max_marks: int | None = None,
    ) -> list[dict]:
        clip = fitz.Rect(clip_rect) if clip_rect is not None else None
        kept: list[dict] = []
        for e in self._rank_elements(elements):
            if "bbox" not in e:
                continue
            rect = fitz.Rect(e["bbox"])
            if not self._intersects(rect, clip):
                continue
            kept.append(dict(e))
            if max_marks and len(kept) >= max_marks:
                break
        return kept

    def render_and_mark(
        self,
        pdf_path: str,
        page_num: int,
        elements: list[dict],
        *,
        clip_rect: tuple[float, float, float, float] | fitz.Rect | None = None,
        dpi: int | None = None,
        max_marks: int | None = None,
        suffix: str | None = None,
        output_stem: str | None = None,
    ) -> tuple[str, list[dict]]:
        """Render PDF page or clipped region and draw red SOM boxes/IDs.

        page_num is 0-based.
        clip_rect uses PDF coordinates in points.
        """
        self._ensure_dir()
        dpi = int(dpi or _cfg("RENDER_DPI", 200))
        max_marks = int(max_marks or _cfg("MAX_SOM_MARKS", 120))

        doc = fitz.open(pdf_path)
        try:
            page = doc[page_num]
            clip = fitz.Rect(clip_rect) if clip_rect is not None else None
            selected = self.filter_elements_for_clip(elements, clip, max_marks=max_marks)
            # Keep this selected copy in the exact same order used for image marks
            # and for the Vision prompt. Do not mutate the full page element list:
            # later dense-page slices must select from all original page elements.
            for idx, item in enumerate(selected):
                item["som_id"] = f"[{idx}]"

            # Draw on a temporary copy-like page object from opened doc. This modifies in-memory only.
            for idx, item in enumerate(selected):
                rect = fitz.Rect(item["bbox"])
                if clip is not None:
                    rect = self._clip_bbox_to_region(rect, clip)
                    if rect.is_empty:
                        continue
                page.draw_rect(rect, color=(1, 0, 0), width=1.0)
                label_pos = (rect.x0, max(0, rect.y0 - 2))
                page.insert_text(label_pos, f"[{idx}]", fontsize=7, color=(1, 0, 0))
                item["som_id"] = f"[{idx}]"

            zoom = dpi / 72.0
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
            name_suffix = suffix or ("full" if clip is None else "clip")
            safe_stem = "" if not output_stem else f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', output_stem)}_"
            output_path = os.path.join(
                _cfg("INTERIM_DIR", "interim"),
                f"{safe_stem}page_{page_num + 1:02d}_{name_suffix}_marked.png",
            )
            pix.save(output_path)
            return output_path, selected
        finally:
            doc.close()
