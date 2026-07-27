from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .structured_parsers import parse_binding, parse_defconfig, parse_kconfig
from .text_extractor import extract_text_chunks, make_text_evidence
from .utils import classify_document, infer_version, relative_posix, sha256_file, short_hash, slug, stable_json_dump, utc_now

SUPPORTED = {".yaml", ".yml", ".txt", ".md", ".rst", ".pdf", ".conf", ".config", ".cfg", ".xlsx", ".xlsm"}
# Binary formats whose bytes must not be decoded as text for version inference.
BINARY_SUFFIXES = {".pdf", ".xlsx", ".xlsm"}


class KnowledgeIndexer:
    def __init__(self, knowledge_dir: Path, output_dir: Path, project_root: Path | None = None, execution_context: dict[str, Any] | None = None):
        self.knowledge_dir = knowledge_dir.resolve()
        self.output_dir = output_dir.resolve()
        self.project_root = (project_root or self.knowledge_dir.parent.parent).resolve()
        self.execution_context = execution_context or {}
        self.generated_at = utc_now()

    def run(self) -> dict[str, Any]:
        documents, catalog, rag_chunks, warnings = [], [], [], []
        seen_ids: set[str] = set()
        for path in self._discover():
            document, entries, chunks, doc_warnings = self._index_document(path, seen_ids)
            documents.append(document)
            catalog.extend(entries)
            rag_chunks.extend(chunks)
            warnings.extend(doc_warnings)
        documents.sort(key=lambda item: item["document_id"])
        catalog.sort(key=lambda item: item["evidence_id"])
        rag_chunks.sort(key=lambda item: item["chunk_id"])
        validation = self._validate(documents, catalog, warnings)
        inputs = self._input_artifacts()
        envelope = self._envelope(inputs)
        index = {**envelope, "artifact_type": "knowledge_index", "data": {"execution_context_status": self._context_status(), "documents": documents}}
        evidence = {**envelope, "artifact_type": "evidence_catalog", "data": {"evidence": catalog}}
        rag = {**envelope, "artifact_type": "rag_chunks", "data": {"warning": "Retrieval-only. A chunk is not an authoritative decision source without linked evidence_catalog entries.", "chunks": rag_chunks}}
        report = {**envelope, "artifact_type": "knowledge_validation_report", "data": validation}
        stable_json_dump(index, self.output_dir / "knowledge_index.json")
        stable_json_dump(evidence, self.output_dir / "evidence_catalog.json")
        stable_json_dump(rag, self.output_dir / "rag_chunks.json")
        stable_json_dump(report, self.output_dir / "knowledge_validation_report.json")
        return {"documents": len(documents), "evidence": len(catalog), "validation": validation}

    def _discover(self) -> list[Path]:
        if not self.knowledge_dir.exists():
            raise FileNotFoundError(f"knowledge directory not found: {self.knowledge_dir}")
        excluded = {"mappings"}
        return sorted(p for p in self.knowledge_dir.rglob("*") if p.is_file() and not any(x in excluded for x in p.relative_to(self.knowledge_dir).parts) and p.suffix.lower() in SUPPORTED)

    def _index_document(self, path: Path, seen_ids: set[str]) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
        doc_type = classify_document(path)
        raw_text = "" if path.suffix.lower() in BINARY_SUFFIXES else path.read_text(encoding="utf-8", errors="replace")
        version, version_status = infer_version(path, raw_text)
        rel = relative_posix(path, self.project_root)
        document_id = f"{doc_type}:{slug(rel)}:{slug(version)}"
        if document_id in seen_ids:
            document_id += f":{sha256_file(path)[:12]}"
        seen_ids.add(document_id)
        warnings: list[str] = []
        if doc_type == "device_tree_binding":
            claims, parser_warnings = parse_binding(path)
            chunks, extract_warnings = extract_text_chunks(path)
        elif doc_type == "kconfig":
            claims, parser_warnings = parse_kconfig(path)
            chunks, extract_warnings = extract_text_chunks(path)
        elif doc_type == "defconfig":
            claims, parser_warnings = parse_defconfig(path)
            chunks, extract_warnings = extract_text_chunks(path)
        else:
            chunks, extract_warnings = extract_text_chunks(path)
            claims, parser_warnings = make_text_evidence(chunks, doc_type), []
        warnings.extend(parser_warnings + extract_warnings)
        applicability = self._applicability(version, version_status)
        document = {"document_id": document_id, "document_type": doc_type, "source_path": rel, "source_sha256": sha256_file(path), "version": version, "version_status": version_status, "applicability": applicability, "chunks": []}
        # Readable slug prefix + short hash of the full (unique) document_id, so evidence IDs
        # stay collision-free even when many document_ids share a long common path prefix.
        doc_tag = f"{slug(document_id, 40).upper()}-{short_hash(document_id).upper()}"
        evidence = []
        for number, claim in enumerate(claims, 1):
            chunk_id = f"{document_id}:claim:{number:04d}"
            locator = claim["locator"]
            document["chunks"].append({"chunk_id": chunk_id, "locator": locator, "entities": self._entities(claim), "extraction_method": claim.get("extraction_method", "deterministic_parser")})
            evidence.append({"evidence_id": f"EV-KNOW-{doc_tag}-{number:04d}", "claim": claim["claim"], "claim_kind": claim["kind"], "value": claim.get("value"), "document_id": document_id, "chunk_id": chunk_id, "source_path": rel, "locator": locator, "extraction_method": claim.get("extraction_method", "deterministic_parser"), "version_applicability": applicability, "confidence": claim["confidence"], "review_notes": self._review_notes(claim, applicability)})
        rag = [{"chunk_id": f"{document_id}:rag:{n:04d}", "document_id": document_id, "source_path": rel, "locator": c["locator"], "text": c["content"], "extraction_method": c["extraction_method"]} for n, c in enumerate(chunks, 1)]
        return document, evidence, rag, [f"{rel}: {w}" for w in warnings]

    def _applicability(self, version: str, status: str) -> dict[str, Any]:
        baseline = self.execution_context.get("software_baseline", {}) if isinstance(self.execution_context, dict) else {}
        target = baseline.get("kernel_branch", "unknown")
        return {"soc_family": self.execution_context.get("soc", {}).get("family", "unknown") if isinstance(self.execution_context, dict) else "unknown", "target_kernel_branch": target, "document_version": version, "status": "candidate" if version != "unknown" and target != "unknown" else "review_required", "reason": "Automatic semantic version compatibility is intentionally not inferred."}

    def _context_status(self) -> str:
        baseline = self.execution_context.get("software_baseline", {}) if isinstance(self.execution_context, dict) else {}
        return "complete_for_phase3" if baseline.get("kernel_branch") else "missing_or_incomplete_execution_context"

    @staticmethod
    def _entities(claim: dict[str, Any]) -> dict[str, list[str]]:
        value = claim.get("value")
        if claim["kind"] == "compatible": return {"compatible": value if isinstance(value, list) else []}
        if claim["kind"] == "property" and isinstance(value, dict): return {"properties": [str(value.get("name"))]}
        if claim["kind"] == "kconfig_symbol" and isinstance(value, dict): return {"kconfig_symbols": [str(value.get("symbol"))]}
        return {}

    @staticmethod
    def _review_notes(claim: dict[str, Any], applicability: dict[str, Any]) -> list[str]:
        notes = []
        if applicability["status"] != "candidate": notes.append("Document-to-execution-context applicability requires review.")
        if claim["confidence"] != "confirmed": notes.append("This is a text-derived label/heading, not a direct hardware configuration requirement.")
        return notes

    def _input_artifacts(self) -> list[dict[str, str]]:
        records = []
        for name in ("hw_diff_report.json", "hw_diff_review.json"):
            path = self.output_dir / name
            if path.exists(): records.append({"path": relative_posix(path, self.project_root), "sha256": sha256_file(path)})
        return records

    def _envelope(self, inputs: list[dict[str, str]]) -> dict[str, Any]:
        return {"schema_version": "1.0", "generated_at": self.generated_at, "tool_version": "phase3-knowledge-indexer-1.0", "execution_context_id": self.execution_context.get("context_id", "missing") if isinstance(self.execution_context, dict) else "missing", "input_artifacts": inputs}

    @staticmethod
    def _validate(documents: list[dict[str, Any]], catalog: list[dict[str, Any]], warnings: list[str]) -> dict[str, Any]:
        errors = []
        ids = [item["evidence_id"] for item in catalog]
        if len(ids) != len(set(ids)): errors.append("duplicate_evidence_id")
        for item in catalog:
            if not item.get("locator"): errors.append(f"missing_locator:{item['evidence_id']}")
            if item["confidence"] == "confirmed" and item["extraction_method"] not in {"deterministic_parser"}: errors.append(f"invalid_confirmed_method:{item['evidence_id']}")
        versions = Counter(d["version_status"] for d in documents)
        return {"status": "passed" if not errors else "review_required", "document_count": len(documents), "evidence_count": len(catalog), "version_status_counts": dict(sorted(versions.items())), "errors": errors, "warnings": sorted(warnings)}
