"""Traceable manifest generation for a PST netlist bundle."""
from __future__ import annotations
import hashlib, json, re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_PST_FILES = ("pstxnet.dat", "pstxprt.dat", "pstchip.dat")
ROOT_PATTERNS = (re.compile(r"\bROOT(?:[_ ]DRAWING|_NAME)?\s*[:=]\s*[\"']?([^\"'\r\n;]+)", re.I),
                 re.compile(r"\bDRAWING(?:[_ ]NUMBER)?\s*[:=]\s*[\"']?([^\"'\r\n;]+)", re.I))
EXPORT_PATTERNS = (re.compile(r"\b(?:EXPORT(?:ED)?|CREATED|DATE(?:_TIME)?)\s*[:=]\s*([^\r\n;]+)", re.I),)

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _read_text(path: Path) -> str:
    # PST exports vary by CAD/version. BOM detection makes the operation robust.
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try: return raw.decode(encoding)
        except UnicodeDecodeError: pass
    return raw.decode("utf-8", errors="replace")

def _first_match(text: str, patterns: tuple[re.Pattern[str], ...]) -> str | None:
    for pattern in patterns:
        hit = pattern.search(text)
        if hit: return hit.group(1).strip().strip('"\' ')
    return None

def build_input_manifest(netlist_dir: str | Path, board_id: str, *, output_path: str | Path | None = None) -> dict[str, Any]:
    """Build a deterministic, serialisable input manifest; write it when requested."""
    directory = Path(netlist_dir).expanduser().resolve()
    files: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    root_drawing = export_time = None
    for name in REQUIRED_PST_FILES:
        path = directory / name
        if not path.is_file():
            warnings.append({"code": "missing_required_file", "file": name})
            continue
        text = _read_text(path)
        root_drawing = root_drawing or _first_match(text, ROOT_PATTERNS)
        export_time = export_time or _first_match(text, EXPORT_PATTERNS)
        stat = path.stat()
        files.append({"name": name, "path": str(path), "sha256": _sha256(path), "size_bytes": stat.st_size,
                      "modified_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()})
    manifest = {"schema": "pst-input-manifest-v1", "board": {"id": board_id, "root_drawing": root_drawing},
                "netlist_dir": str(directory), "files": sorted(files, key=lambda item: item["name"]),
                "export_time": export_time, "complete": not warnings, "warnings": warnings}
    if output_path:
        target = Path(output_path); target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest
