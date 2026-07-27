"""Phase 5 — Source Code Inventory & Source Resolution.

Two layers (README §506, §517), built by different means (see docs/phase5_design.md §0):

* Declaration layer (``source_code_inventory.json``) — parses SOURCE: DTS/DTSI nodes with
  file:line provenance (``dts_declaration``), Kconfig/defconfig settings (``kconfig_scan``),
  plus per-root git provenance (``provenance``).
* Effective layer (``source_resolution_graph.json``) — uses BUILD ARTIFACTS as ground
  truth: ``dtc -I dtb -O dts`` on the built ``.dtb`` (``dts_resolution``) and the built
  ``.config`` (``kconfig_scan.requested_vs_effective``). No build artifact ⇒
  ``resolution_source:"unavailable"`` and Phase 6 can only ``review_required``.

Design invariant — baseline source is REFERENCE ONLY:
    WNC roots (``linux_root``/``uboot_root``) are the sole ``audit_target``. The optional
    baseline roots are ``reference`` (porting template / removal ground truth), never audited.

Not yet wired (tracked, and surfaced in ``data.notes`` so nothing is silently dropped):
    driver compatible-match-table scan, and the (costly) full-tree Kconfig-symbol
    declaration scan (opt in via ``kconfig_symbol_subdirs``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from phase3_knowledge.utils import relative_posix, stable_json_dump, utc_now

from . import dts_declaration, dts_resolution, kconfig_scan, provenance, schemas, uboot_scan

ARTIFACT_TYPE = schemas.ARTIFACT_TYPE
RESOLUTION_ARTIFACT_TYPE = schemas.RESOLUTION_ARTIFACT_TYPE

PLANNED_INVENTORY_STAGES = [
    "dts_declarations", "dts_include_phandle", "kconfig_symbols",
    "uboot_config", "driver_match_tables", "source_root_provenance",
]
PLANNED_RESOLUTION_STAGES = [
    "defconfig_selection", "kconfig_dependency_closure", "top_level_dts",
    "dtsi_include_overlay_chain", "node_property_override_chain",
    "effective_node_status", "driver_binding_candidate",
]

# execution_context tokens that mean "not really provided".
_PLACEHOLDERS = {"", "unknown", "optional", "none", "required-for-audit", "required-if-uboot-in-scope"}


def _real(value: Any) -> str | None:
    return value if value and str(value).strip().lower() not in _PLACEHOLDERS else None


class SourceScanner:
    """Phase 5 scanner. WNC roots = audit target; baseline roots = reference-only."""

    def __init__(
        self,
        *,
        linux_root: Path,
        uboot_root: Path | None,
        baseline_linux_root: Path | None,
        baseline_uboot_root: Path | None,
        board_name: str,
        context: dict[str, Any],
        output_dir: Path,
        project_root: Path,
        kconfig_symbol_subdirs: list[str] | None = None,
    ):
        self.linux_root = linux_root
        self.uboot_root = uboot_root
        self.baseline_linux_root = baseline_linux_root
        self.baseline_uboot_root = baseline_uboot_root
        self.board_name = board_name
        self.context = context or {}
        self.output_dir = output_dir.resolve()
        self.project_root = project_root.resolve()
        self.kconfig_symbol_subdirs = kconfig_symbol_subdirs
        self.generated_at = utc_now()

    # ── public entry ───────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        targets = self._scan_targets()
        env = schemas.envelope(
            generated_at=self.generated_at,
            execution_context_id=self.context.get("context_id", "missing"),
            input_artifacts=[],  # source trees identified by git provenance, not file hash
        )
        common_data = {
            "board_name": self.board_name,
            "scan_targets": targets,
            "provenance": {t["path"]: t["provenance"] for t in targets},
        }

        declaration, dts_nodes, uboot_audit_dts, inv_unresolved, inv_notes = self._build_inventory()
        resolution = self._build_resolution(dts_nodes, uboot_audit_dts, declaration)

        inventory_doc = {
            **env,
            "artifact_type": schemas.ARTIFACT_TYPE,
            "status": schemas.STATUS_COMPLETED,
            "data": {
                **common_data,
                "declaration_layer": declaration,
                "unresolved": inv_unresolved,
                "notes": inv_notes,
                "planned_stages": PLANNED_INVENTORY_STAGES,
            },
        }
        resolution_doc = {
            **env,
            "artifact_type": schemas.RESOLUTION_ARTIFACT_TYPE,
            "status": schemas.STATUS_COMPLETED,
            "data": {
                **common_data,
                "board_target": self._board_target(),
                **resolution,
                "planned_stages": PLANNED_RESOLUTION_STAGES,
            },
        }
        stable_json_dump(inventory_doc, self.output_dir / "source_code_inventory.json")
        stable_json_dump(resolution_doc, self.output_dir / "source_resolution_graph.json")

        return {
            "status": schemas.STATUS_COMPLETED,
            "board_name": self.board_name,
            "dts_node_count": len(dts_nodes),
            "defconfig_setting_count": len(declaration["defconfig_settings"]),
            "resolution_source": resolution["resolution_source"],
            "effective_node_count": resolution["stats"]["effective_node_count"],
            "source_linked_count": resolution["stats"]["source_linked_count"],
            "uboot_dts_node_count": len(uboot_audit_dts),
            "uboot_resolution_source": resolution["effective_config"]["uboot"].get("resolution_source", "unavailable"),
            "audit_targets": [t for t in targets if t["role"] == schemas.ROLE_AUDIT_TARGET],
            "reference_sources": [t for t in targets if t["role"] == schemas.ROLE_REFERENCE],
            "notes": inv_notes,
        }

    # ── target resolution ───────────────────────────────────────────────────────

    def _scan_targets(self) -> list[dict[str, Any]]:
        specs = [
            (schemas.ROLE_AUDIT_TARGET, "linux", self.linux_root),
            (schemas.ROLE_AUDIT_TARGET, "uboot", self.uboot_root),
            (schemas.ROLE_REFERENCE, "linux", self.baseline_linux_root),
            (schemas.ROLE_REFERENCE, "uboot", self.baseline_uboot_root),
        ]
        targets: list[dict[str, Any]] = []
        for role, kind, root in specs:
            if root is None:
                continue
            targets.append({
                "role": role, "kind": kind,
                "path": relative_posix(root, self.project_root),
                "exists": root.exists(),
                "provenance": provenance.probe(root),
            })
        return targets

    def _board_target(self) -> dict[str, Any]:
        build = self.context.get("build_targets", {})
        return {
            "board_name": self.board_name,
            "kernel_defconfig": build.get("kernel_defconfig"),
            "uboot_defconfig": build.get("uboot_defconfig"),
            "dtb": build.get("dtb"),
        }

    # ── declaration layer ────────────────────────────────────────────────────────

    def _build_inventory(self) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
        notes: list[str] = []
        unresolved: list[dict[str, Any]] = []
        tokens = self._dts_tokens()

        # ── kernel ──
        dts_nodes: list[dict[str, Any]] = []
        dts_includes: list[dict[str, Any]] = []
        defconfig_settings: list[dict[str, Any]] = []
        kconfig_symbols: list[dict[str, Any]] = []

        for role, root in self._linux_roots():
            if not root.exists():
                notes.append(f"{role} linux root does not exist: {relative_posix(root, self.project_root)}")
                continue
            dts_files = self._discover_dts(root, tokens)
            if not dts_files:
                notes.append(f"{role}: no kernel DTS matched tokens {sorted(tokens)} under {relative_posix(root, self.project_root)}")
            tree = dts_declaration.scan_dts_tree(dts_files, self.project_root, role=role)
            dts_nodes.extend(tree["dts_nodes"])
            dts_includes.extend(tree["dts_includes"])
            unresolved.extend(tree["unresolved"])
            defconfig_settings.extend(
                kconfig_scan.scan_defconfig_settings(self._discover_defconfigs(root), self.project_root, scope="kernel", role=role)
            )
            if self.kconfig_symbol_subdirs:
                kfiles = kconfig_scan.discover_kconfig_files(root, self.kconfig_symbol_subdirs)
                kconfig_symbols.extend(kconfig_scan.scan_symbols(kfiles, self.project_root, scope="kernel", role=role))

        # ── U-Boot (kept separate per README §561) ──
        uboot = {"dts_nodes": [], "dts_includes": [], "defconfig_settings": [], "config_headers": [], "kconfig_symbols": []}
        uboot_audit_dts: list[dict[str, Any]] = []
        uboot_defconfig_name = _real((self.context.get("build_targets", {}) or {}).get("uboot_defconfig"))
        uboot_roots = self._uboot_roots()
        for role, root in uboot_roots:
            if not root.exists():
                notes.append(f"{role} uboot root does not exist: {relative_posix(root, self.project_root)}")
                continue
            ub = uboot_scan.build_inventory(root, self.project_root, tokens=tokens,
                                            defconfig_name=uboot_defconfig_name, role=role,
                                            kconfig_symbol_subdirs=self.kconfig_symbol_subdirs)
            for key in ("dts_nodes", "dts_includes", "defconfig_settings", "config_headers", "kconfig_symbols"):
                uboot[key].extend(ub[key])
            unresolved.extend({**u, "scope": "uboot"} for u in ub["unresolved"])
            if role == schemas.ROLE_AUDIT_TARGET:
                uboot_audit_dts = ub["dts_nodes"]
        if not uboot_roots:
            notes.append("no U-Boot root provided; uboot layers empty")

        if not self.kconfig_symbol_subdirs:
            notes.append("kconfig_symbol declaration scan skipped for cost; pass kconfig_symbol_subdirs to enable")
        notes.append("driver_match_tables scan not implemented yet")

        declaration = {
            "dts_nodes": dts_nodes,
            "dts_includes": dts_includes,
            "kconfig_symbols": kconfig_symbols,
            "defconfig_settings": defconfig_settings,
            "uboot": uboot,
            "driver_match_tables": [],
        }
        return declaration, dts_nodes, uboot_audit_dts, unresolved, notes

    # ── effective layer ────────────────────────────────────────────────────────

    def _build_resolution(self, dts_nodes: list[dict[str, Any]], uboot_audit_dts: list[dict[str, Any]], declaration: dict[str, Any]) -> dict[str, Any]:
        # ── kernel ──
        dts_res = dts_resolution.resolve(self._find_dtb(), dts_nodes)
        config_path = self._find_kernel_config()
        audit_defconfig = [d for d in declaration["defconfig_settings"] if d["role"] == schemas.ROLE_AUDIT_TARGET]
        effective_cfg = kconfig_scan.load_effective_config(config_path) if config_path else None
        kconfig_effective = kconfig_scan.requested_vs_effective(audit_defconfig, effective_cfg)

        unresolved = [{**u, "scope": "kernel"} for u in dts_res["unresolved"]]
        if kconfig_effective["resolution"] == "incomplete":
            unresolved.append({"kind": "kconfig_effective_unavailable", "reason": "no built .config", "scope": "kernel"})

        # ── U-Boot (audit target only for the effective layer) ──
        uboot_defconfig_audit = [d for d in declaration["uboot"]["defconfig_settings"] if d["role"] == schemas.ROLE_AUDIT_TARGET]
        uboot_res = uboot_scan.build_resolution(self.uboot_root, dts_nodes=uboot_audit_dts, defconfig_settings=uboot_defconfig_audit)
        unresolved.extend({**u, "scope": "uboot"} for u in uboot_res["unresolved"])
        if uboot_res["kconfig"]["resolution"] == "incomplete" and uboot_defconfig_audit:
            unresolved.append({"kind": "kconfig_effective_unavailable", "reason": "no built u-boot .config", "scope": "uboot"})

        return {
            "resolution_source": dts_res["resolution_source"],
            "effective_config": {
                "dts": dts_res["dts"],
                "kconfig": kconfig_effective,
                "uboot": uboot_res,
            },
            "unresolved": unresolved,
            "warnings": dts_res["warnings"],
            "stats": dts_res["stats"],
        }

    # ── discovery helpers ────────────────────────────────────────────────────────

    def _linux_roots(self) -> list[tuple[str, Path]]:
        roots = [(schemas.ROLE_AUDIT_TARGET, self.linux_root)]
        if self.baseline_linux_root is not None:
            roots.append((schemas.ROLE_REFERENCE, self.baseline_linux_root))
        return roots

    def _uboot_roots(self) -> list[tuple[str, Path]]:
        roots: list[tuple[str, Path]] = []
        if self.uboot_root is not None:
            roots.append((schemas.ROLE_AUDIT_TARGET, self.uboot_root))
        if self.baseline_uboot_root is not None:
            roots.append((schemas.ROLE_REFERENCE, self.baseline_uboot_root))
        return roots

    def _dts_tokens(self) -> set[str]:
        tokens: set[str] = set()
        family = (self.context.get("soc", {}) or {}).get("family", "")
        soc_token = "".join(ch for ch in str(family).lower() if ch.isalnum())
        if soc_token:
            tokens.add(soc_token)
        if self.board_name:
            tokens.add(self.board_name.lower())
        return tokens or {"imx"}

    @staticmethod
    def _discover_dts(root: Path, tokens: set[str]) -> list[Path]:
        """DTS/DTSI whose filename matches a token (bounds the walk to the SoC family
        instead of every SoC's device trees in the kernel tree)."""
        base = root / "arch" if (root / "arch").is_dir() else root
        found: set[Path] = set()
        for pattern in ("*.dts", "*.dtsi"):
            for path in base.rglob(pattern):
                if path.is_file() and any(tok in path.name.lower() for tok in tokens):
                    found.add(path)
        return sorted(found)

    def _discover_defconfigs(self, root: Path) -> list[Path]:
        name = _real((self.context.get("build_targets", {}) or {}).get("kernel_defconfig"))
        return kconfig_scan.discover_defconfigs(root, names=[name] if name else None)

    def _find_dtb(self) -> Path | None:
        dtb = _real((self.context.get("build_targets", {}) or {}).get("dtb"))
        if not dtb:
            return None
        candidate = Path(dtb)
        if candidate.is_file():
            return candidate
        if self.linux_root and self.linux_root.exists():  # dtbs land in-tree for in-tree builds
            for hit in sorted(self.linux_root.rglob(candidate.name)):
                if hit.is_file():
                    return hit
        return None

    def _find_kernel_config(self) -> Path | None:
        if self.linux_root:
            config = self.linux_root / ".config"
            if config.is_file():
                return config
        return None
