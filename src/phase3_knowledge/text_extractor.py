from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .utils import read_text_with_fallback


def extract_text_chunks(path: Path, max_lines_per_chunk: int = 80) -> tuple[list[dict[str, Any]], list[str]]:
    if path.suffix.lower() == ".pdf":
        return _extract_pdf(path)
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        return _extract_xlsx(path)
    text = read_text_with_fallback(path)
    lines = text.splitlines()
    chunks = []
    for start in range(0, len(lines), max_lines_per_chunk):
        part = lines[start:start + max_lines_per_chunk]
        content = "\n".join(part).strip()
        if content:
            chunks.append({"content": content, "locator": {"line_start": start + 1, "line_end": start + len(part)}, "extraction_method": "deterministic_text_read"})
    return chunks, []


def _extract_pdf(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return [], ["pymupdf_not_installed: PDF indexed as document only; no evidence extracted"]
    chunks = []
    warnings = []
    try:
        document = fitz.open(path)
        for index, page in enumerate(document, 1):
            content = page.get_text("text").strip()
            if content:
                chunks.append({"content": content, "locator": {"page": index}, "extraction_method": "pymupdf_text"})
            else:
                warnings.append(f"page_{index}_has_no_extractable_text")
    except Exception as exc:
        return [], [f"pdf_extract_failed: {exc}"]
    return chunks, warnings


def _extract_xlsx(path: Path, max_rows_per_chunk: int = 200) -> tuple[list[dict[str, Any]], list[str]]:
    """Extract spreadsheet (e.g. BOM) cells as row-oriented text chunks.

    Each chunk keeps a {sheet, row_start, row_end} locator so any recalled text
    (e.g. a DNP/assembly cell) stays traceable to a fixed spreadsheet position.
    Degrades to a warning (no crash) when openpyxl is unavailable, mirroring the
    PyMuPDF path so the offline pipeline still runs.
    """
    try:
        from openpyxl import load_workbook
    except ImportError:
        return [], ["openpyxl_not_installed: spreadsheet indexed as document only; no evidence extracted"]
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        return [], [f"xlsx_open_failed: {exc}"]
    chunks: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        for sheet in workbook.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            if not rows:
                warnings.append(f"sheet_{sheet.title}_empty")
                continue
            for start in range(0, len(rows), max_rows_per_chunk):
                block = rows[start:start + max_rows_per_chunk]
                lines = ["\t".join("" if cell is None else str(cell) for cell in row).rstrip() for row in block]
                content = "\n".join(line for line in lines if line).strip()
                if content:
                    chunks.append({"content": content, "locator": {"sheet": sheet.title, "row_start": start + 1, "row_end": start + len(block)}, "extraction_method": "openpyxl_cells"})
    finally:
        workbook.close()
    return chunks, warnings


def make_text_evidence(chunks: list[dict[str, Any]], document_type: str) -> list[dict[str, Any]]:
    """Create conservative searchable evidence. No inferred hardware setting is emitted."""
    evidence = []
    key_pattern = re.compile(r"(?im)^\s*(?:#{1,6}\s+|[A-Z][A-Za-z0-9 _/-]{3,}:)(.{0,200})$")
    for chunk in chunks:
        content = chunk["content"]
        matches = key_pattern.findall(content)
        if not matches:
            continue
        for title in matches[:20]:
            evidence.append({
                "kind": "document_heading_or_label",
                "claim": f"Document contains section/label: {title.strip()}",
                "value": title.strip(),
                "locator": chunk["locator"],
                "confidence": "likely" if document_type != "device_tree_binding" else "weak",
                "extraction_method": chunk["extraction_method"],
            })
    return evidence
