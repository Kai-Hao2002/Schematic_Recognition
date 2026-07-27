from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TEXT_EXTENSIONS = {".txt", ".md", ".rst", ".yaml", ".yml", ".dts", ".dtsi", ".conf", ".cfg", ".kconfig"}
PDF_EXTENSIONS = {".pdf"}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def stable_json_dump(payload: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def read_text_with_fallback(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "big5", "cp950", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def short_hash(value: str, length: int = 10) -> str:
    """Stable short hex digest of a string, for deterministic collision-free IDs."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]


def slug(value: str, limit: int = 96) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip())
    value = re.sub(r"-+", "-", value).strip("-._")
    return (value or "unknown")[:limit]


def relative_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def classify_document(path: Path) -> str:
    name = path.name.lower()
    suffix = path.suffix.lower()
    if suffix in {".yaml", ".yml"} and ("binding" in path.as_posix().lower() or "compatible:" in read_text_with_fallback(path)[:5000]):
        return "device_tree_binding"
    if name in {"kconfig", "kconfig.debug"} or name.startswith("kconfig"):
        return "kconfig"
    if "defconfig" in name or suffix in {".config", ".conf"}:
        return "defconfig"
    if suffix in {".xlsx", ".xlsm"}:
        return "bom_or_spreadsheet"
    if suffix in PDF_EXTENSIONS:
        return "datasheet_or_manual"
    if suffix in {".md", ".rst", ".txt"}:
        return "bsp_or_module_document"
    if suffix in {".dts", ".dtsi"}:
        return "source_reference"
    return "unknown"


def infer_version(path: Path, text: str = "") -> tuple[str, str]:
    """Return (version, status); never claim an unknown version is confirmed."""
    patterns = [
        r"(?im)^\s*(?:version|revision|release)\s*[:#-]?\s*([A-Za-z0-9._+/-]+)",
        r"(?i)linux[-_ ]?(v?\d+\.\d+(?:\.\d+)?)",
        r"(?i)u-boot[-_ ]?(v?\d{4}\.\d{2}(?:\.\d+)?)",
    ]
    sample = text[:10000]
    for pattern in patterns:
        match = re.search(pattern, sample)
        if match:
            return match.group(1), "declared_or_detected"
    for parent in path.parents:
        match = re.search(r"(?:linux|kernel|uboot|u-boot)[-_]?(v?\d+[\w.-]*)", parent.name, re.I)
        if match:
            return match.group(1), "path_inferred"
    return "unknown", "unknown"
