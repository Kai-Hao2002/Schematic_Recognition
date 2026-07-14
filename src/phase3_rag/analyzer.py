import json
import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx
from openai import OpenAI
from config import Config


class SoftwareImpactAnalyzer:
    """
    Phase 3: Convert Phase 2 hardware diff report into BSP/software impact tasks.

    Important positioning:
    - This is a review checklist generator, not a sign-off tool.
    - PDF-derived netlist evidence is approximate.
    - Net label presence does not imply a feature is routed/enabled.
    - Connector/module-side pins do not imply SoC host/controller enablement.

    API calling style is intentionally kept unchanged:
        OpenAI(base_url=Config.ORION_BASE_URL,
               api_key=Config.ORION_API_KEY,
               http_client=httpx.Client(verify=False))
        self.client.chat.completions.create(...)
    """

    SCHEMA = "phase3-software-impact-analysis-v1"

    KNOWN_NOT_NEW_PMIC_FAMILIES = ["PCA9452"]

    VALID_CONFIG_RE = re.compile(r"^CONFIG_[A-Z0-9_]+$")

    # PCIe labels that commonly appear on connector/module side only.
    PCIE_CONNECTOR_ONLY_TOKENS = {
        "PCIE_CLKREQ_L",
        "PCIE_RST_L",
        "PCIE_WAKE_L",
        "PCIE_RX_N",
        "PCIE_RX_P",
        "PCIE_TX_N",
        "PCIE_TX_P",
        "PCIE_CLK_N",
        "PCIE_CLK_P",
        "PCIE_REFCLK_N",
        "PCIE_REFCLK_P",
    }

    # Evidence that is strong enough to consider real SoC host/controller-side PCIe enablement.
    PCIE_HOST_SIDE_TOKENS = {
        "IMX_PCIE",
        "MX93_PCIE",
        "IOMUXC_PCIE",
        "SOC_PCIE",
        "PCIE_HOST",
        "PCIE_CTRL",
        "PCIE_CONTROLLER",
        "PCIE_PHY",
        "IMX93_PCIE",
    }

    def __init__(self):
        self.client = OpenAI(
            base_url=Config.ORION_BASE_URL,
            api_key=Config.ORION_API_KEY,
            http_client=httpx.Client(verify=False)
        )

    # ---------------------------------------------------------------------
    # Public entry
    # ---------------------------------------------------------------------
    def analyze_impact(self, diff_json_path: str, output_path: str, use_llm: bool = True) -> dict:
        print("🧠 開始進行 Phase 3: 軟硬體影響評估與任務生成...")

        with open(diff_json_path, "r", encoding="utf-8") as f:
            diff_data = json.load(f)

        kb_text, kb_sources = self._load_knowledge_base()
        diff_summary = self._build_diff_evidence_summary(diff_data)

        base_tasks = self._generate_rule_based_tasks(diff_summary)
        base_tasks = self._normalize_tasks(base_tasks)
        base_tasks = self._sanitize_tasks_against_evidence(base_tasks, diff_summary)
        base_tasks = self._normalize_tasks(base_tasks)

        report = {
            "schema": self.SCHEMA,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "analysis_metadata": {
                "analysis_mode": "rule_based",
                "fallback_used": True,
                "llm_parse_success": False,
                "llm_finish_reason": None,
                "llm_error": None,
                "llm_retry_count": 0,
                "llm_first_finish_reason": None,
                "llm_response_mode": "not_used",
                "llm_partial_recovery": False,
                "llm_attempts": [],
            },
            "summary": (
                "Generated conservative BSP/software impact checklist from Phase 2 hardware diff. "
                "All tasks require schematic/CAD/BSP review before implementation."
            ),
            "confidence_note": (
                "PDF-derived netlist evidence is approximate. Treat this output as a software impact "
                "review checklist, not as final implementation specification."
            ),
            "assumptions": [
                "Net label presence does not prove electrical connectivity or feature enablement.",
                "Connector/module-side pin exposure does not prove i.MX93 host/controller routing.",
                "Power rail alias normalization is heuristic and requires schematic/CAD review.",
                "Part-number hints extracted from PDF text may be incomplete.",
            ],
            "knowledge_sources_used": kb_sources,
            "diff_evidence_summary": diff_summary,
            "software_tasks": base_tasks,
            "jira_tasks": self._to_jira_tasks(base_tasks),
        }

        if use_llm:
            report = self._augment_with_llm(report, kb_text, diff_summary)

        report = self._normalize_report(report, diff_summary)

        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        with open(output, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

        print(f"✅ 評估完成！軟體任務報告已儲存至：{output_path}")
        return report

    # ---------------------------------------------------------------------
    # Knowledge base
    # ---------------------------------------------------------------------
    def _load_knowledge_base(self) -> Tuple[str, List[dict]]:
        kb_dir = Path(getattr(Config, "KNOWLEDGE_DIR", "data/knowledge"))
        kb_path = kb_dir / "imx93_bsp_guide.txt"

        if not kb_path.exists():
            return "No specific knowledge base provided.", []

        text = kb_path.read_text(encoding="utf-8", errors="ignore")
        chunks = self._chunk_text(text, max_chars=2500)
        sources = []
        for idx, chunk in enumerate(chunks[:3], 1):
            if chunk.strip():
                sources.append({
                    "chunk_id": f"imx93_bsp_guide.txt:{idx}",
                    "source": str(kb_path),
                })
        return "\n\n".join(chunks[:3]), sources

    def _chunk_text(self, text: str, max_chars: int = 2500) -> List[str]:
        paras = re.split(r"\n\s*\n", text)
        chunks = []
        current = []
        current_len = 0
        for p in paras:
            if current_len + len(p) > max_chars and current:
                chunks.append("\n\n".join(current))
                current = [p]
                current_len = len(p)
            else:
                current.append(p)
                current_len += len(p)
        if current:
            chunks.append("\n\n".join(current))
        return chunks or [text[:max_chars]]

    # ---------------------------------------------------------------------
    # Diff summary / evidence extraction
    # ---------------------------------------------------------------------
    def _build_diff_evidence_summary(self, diff_data: dict) -> dict:
        classified = diff_data.get("classified_diff", {}) or {}
        high = classified.get("high_confidence", {}) or {}
        review = classified.get("review_required", {}) or {}

        power_diff = diff_data.get("power_rail_diff", {}) or {}
        net_inv = diff_data.get("net_inventory_diff", {}) or {}
        topology = diff_data.get("topology_diff", {}) or {}

        hardware_hints = self._collect_hardware_hints(diff_data)
        hardware_part_diff = self._build_hardware_part_diff(hardware_hints)

        high_added = self._as_name_list(
            high.get("topology_added_connected_nets")
            or topology.get("high_confidence_added_connected_nets")
            or topology.get("added_connected_nets")
            or []
        )
        high_removed = self._as_name_list(
            high.get("topology_removed_connected_nets")
            or topology.get("high_confidence_removed_connected_nets")
            or topology.get("removed_connected_nets")
            or []
        )
        high_changed = self._as_name_list(
            high.get("topology_changed_connected_nets")
            or topology.get("high_confidence_changed_connected_nets")
            or []
        )

        power_added = self._as_name_list(high.get("power_rail_added") or power_diff.get("added") or [])
        power_removed = self._as_name_list(high.get("power_rail_removed") or power_diff.get("removed") or [])

        review_added = self._as_name_list(review.get("topology_added_connected_nets") or [])
        review_removed = self._as_name_list(review.get("topology_removed_connected_nets") or [])
        ref_added = self._as_name_list(review.get("reference_only_added_connected_nets") or topology.get("reference_only_added_connected_nets") or [])

        all_evidence = sorted(set(
            high_added + high_removed + high_changed + power_added + power_removed +
            review_added + review_removed + ref_added +
            self._as_name_list(net_inv.get("added") or []) +
            self._as_name_list(net_inv.get("removed") or [])
        ))

        domains = self._classify_evidence_by_domain(all_evidence, power_added + power_removed)

        return {
            "report_metadata": diff_data.get("metadata", {}),
            "summary_counts": diff_data.get("summary", {}),
            "high_confidence": {
                "topology_added_connected_nets": high_added,
                "topology_removed_connected_nets": high_removed,
                "topology_changed_connected_nets": high_changed,
                "power_rail_added": power_added,
                "power_rail_removed": power_removed,
            },
            "review_required": {
                "topology_added_connected_nets": review_added[:100],
                "topology_removed_connected_nets": review_removed[:100],
                "reference_only_added_connected_nets": ref_added[:100],
                "net_inventory_added": self._as_name_list(review.get("net_inventory_added") or net_inv.get("added") or [])[:100],
                "net_inventory_removed": self._as_name_list(review.get("net_inventory_removed") or net_inv.get("removed") or [])[:100],
            },
            "power_rail_diff": {
                "added": self._as_name_list(power_diff.get("added") or []),
                "removed": self._as_name_list(power_diff.get("removed") or []),
                "common_count": power_diff.get("common_count"),
                "base_count": power_diff.get("base_count"),
                "custom_count": power_diff.get("custom_count"),
            },
            "normalization_details": diff_data.get("normalization_details", {}),
            "hardware_hints_from_filtered_part_numbers": hardware_hints,
            "hardware_part_diff": hardware_part_diff,
            "domain_evidence": domains,
        }

    def _collect_hardware_hints(self, obj: Any) -> List[str]:
        """
        Recursively collect part/package hints.

        Phase 2 intentionally filters part numbers/package codes out of net labels.
        Those filtered labels are still useful for Phase 3 hardware-part evidence,
        especially eMMC/PMIC/charger part changes.  Preserve side information as:
            baseline:<part>
            custom:<part>
        """
        hints: List[str] = []

        def maybe_add(side: Optional[str], name: Any, reason: str = "") -> None:
            if name is None:
                return
            n = str(name).strip()
            if not n:
                return
            r = str(reason or "").lower()
            looks_like_part = (
                "part" in r
                or "package" in r
                or re.match(r"^(?:MTFC|MT53|PIMX|MIMX|PCA|PF|BQ|TPS|NX|W25|IS25|GD25)[A-Z0-9\-_.]{4,}$", n, re.I)
                or re.search(r"_(?:BGA|FBGA|VFBGA|LFBGA|QFN|TQFN|QFP|TQFP|LQFP|DFN|WLCSP|LGA|SON|SOT)\d+P?$", n, re.I)
            )
            if not looks_like_part:
                return
            if side in {"baseline", "custom"}:
                hints.append(f"{side}:{n}")
            else:
                hints.append(n)

        # Direct structured Phase 2 normalization details.
        norm = obj.get("normalization_details", {}) if isinstance(obj, dict) else {}
        if isinstance(norm, dict):
            for side in ("baseline", "custom"):
                side_data = norm.get(side, {}) or {}
                if isinstance(side_data, dict):
                    for entry in side_data.get("filtered_net_labels", []) or []:
                        if isinstance(entry, dict):
                            maybe_add(side, entry.get("name"), entry.get("reason", ""))
                    for entry in side_data.get("filtered_power_rails", []) or []:
                        if isinstance(entry, dict):
                            maybe_add(side, entry.get("name"), entry.get("reason", ""))

        def walk(x: Any, path: str = "") -> None:
            side = "baseline" if "/baseline" in path.lower() else "custom" if "/custom" in path.lower() else None
            if isinstance(x, dict):
                # Generic dict entry of the form {name, reason}.
                if "name" in x and "reason" in x:
                    maybe_add(side, x.get("name"), x.get("reason", ""))
                for k, v in x.items():
                    lk = str(k).lower()
                    if "hardware_hints" in lk or "part_number" in lk or "filtered_part" in lk:
                        if isinstance(v, list):
                            for i in v:
                                maybe_add(side, i, "part")
                        elif isinstance(v, (str, int, float)):
                            maybe_add(side, v, "part")
                    walk(v, f"{path}/{k}")
            elif isinstance(x, list):
                for item in x[:1000]:
                    walk(item, path)

        walk(obj)

        # Keep order, remove duplicates.
        seen = set()
        out = []
        for h in hints:
            if h not in seen:
                seen.add(h)
                out.append(h)
        return out

    def _build_hardware_part_diff(self, hints: Iterable[str]) -> dict:
        baseline_parts = set()
        custom_parts = set()
        unknown_parts = set()

        for raw in hints or []:
            s = str(raw).strip()
            if not s:
                continue
            side = None
            body = s
            m = re.match(r"^(baseline|base|official|custom|wnc)\s*[:=]\s*(.+)$", s, re.I)
            if m:
                side = m.group(1).lower()
                body = m.group(2).strip()

            # Split common separators but preserve package-like tokens.
            candidates = re.split(r"[,;\n\t]+", body)
            for c in candidates:
                part = c.strip().strip("'\"")
                if not part:
                    continue
                if side in {"baseline", "base", "official"}:
                    baseline_parts.add(part)
                elif side in {"custom", "wnc"}:
                    custom_parts.add(part)
                else:
                    unknown_parts.add(part)

        # If no side was provided, expose unknowns in both lists only as inventory hints.
        if unknown_parts and not baseline_parts and not custom_parts:
            custom_parts |= unknown_parts

        common = baseline_parts & custom_parts
        return {
            "baseline_parts": sorted(baseline_parts),
            "custom_parts": sorted(custom_parts),
            "common_parts": sorted(common),
            "custom_only_parts": sorted(custom_parts - baseline_parts),
            "baseline_only_parts": sorted(baseline_parts - custom_parts),
        }

    def _as_name_list(self, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, dict):
            return sorted(str(k) for k in value.keys())
        if isinstance(value, list):
            out = []
            for item in value:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict):
                    out.append(str(item.get("net_name") or item.get("name") or item.get("id") or item))
                else:
                    out.append(str(item))
            return sorted(set(out))
        return [str(value)]

    def _classify_evidence_by_domain(self, nets: List[str], rails: List[str]) -> dict:
        u = [n.upper() for n in nets]
        r = [x.upper() for x in rails]

        def pick(tokens: Iterable[str], source: Optional[List[str]] = None) -> List[str]:
            src = u if source is None else source
            toks = tuple(t.upper() for t in tokens)
            return sorted({nets[i] for i, n in enumerate(u) if any(t in n for t in toks)}) if source is None else sorted({x for x in source if any(t in x for t in toks)})

        storage_specific = []
        for n in nets:
            nu = n.upper()
            if any(t in nu for t in ["EMMC", "USDHC", "SDIO", "SD_CARD", "SD1", "SD2", "SD3"]):
                storage_specific.append(n)
            elif re.search(r"(^|_)SD[0-9]_(CLK|CMD|DATA|D[0-9]|STROBE|RESET)", nu):
                storage_specific.append(n)

        pcie_specific = []
        for n in nets:
            nu = n.upper()
            if "PCIE" in nu or "PCI_E" in nu:
                pcie_specific.append(n)

        usb_specific = []
        for n in nets:
            nu = n.upper()
            if any(t in nu for t in ["USB", "VBUS", "TYPEC", "TYPE_C", "CC1", "CC2", "SBU", "OTG"]):
                usb_specific.append(n)

        return {
            "wireless_wifi_bt_rf": sorted(set(
                pick(["WIFI", "WL_", "BT_", "BT", "RF", "ANT", "QCOM"])
                + [n for n in nets if any(t in n.upper() for t in [
                    "SD3_", "USDHC3", "SDIO_HOST_WAKE", "SDIO_DEV_WAKE", "SDIO_DEVICE_WAKE",
                    "WL_WAKE_OUT", "BT_WAKE_OUT", "WIFI_1V8", "WIFI_3V3", "WIFI_1V8_EN", "WIFI_3V3_EN"
                ])]
            )),
            "usb_typec": sorted(set(usb_specific + [x for x in rails if any(t in x.upper() for t in ["USB", "VBUS", "TYPEC", "TYPE_C"])])),
            "power_regulator_pmic": sorted(set([
                x for x in rails
                if any(t in x.upper() for t in ["VDD", "NVCC", "BUCK", "LDO", "PMIC"])
                and not x.upper().startswith("WIFI_")
                and not re.match(r"^VDD_CORE_V[HLM](?:_|$)", x.upper())
            ] + pick(["PMIC", "PWR", "ONOFF"], None))),
            "boot_reset_power_mgmt": pick(["POR", "RESET", "RST", "BOOT_MODE", "ONOFF", "PMIC_ON_REQ", "PMIC_STBY_REQ"]),
            "storage_sd_emmc": sorted(set(storage_specific)),
            "ethernet": pick(["ENET", "ETH", "RGMII", "MDIO", "MDC"]),
            "pcie": sorted(set(pcie_specific)),
            "audio_pcm_i2s": pick(["SAI", "I2S", "PCM", "AUDIO"]),
            "debug_jtag_gpio_lga": pick(["JTAG", "DAP", "GPIO", "LGA", "TEST"]),
            "camera_display_mipi_lvds": pick(["MIPI", "CSI", "DSI", "LVDS", "LCDIF", "CAM", "PANEL"]),
            "ddr_memory": pick(["DRAM", "LPDDR", "DDR", "DQS", "DQM"]),
            "i2c_spi_uart_can_adc": pick(["I2C", "SPI", "UART", "CAN", "ADC"]),
        }

    # ---------------------------------------------------------------------
    # Rule-based task generation
    # ---------------------------------------------------------------------
    def _generate_rule_based_tasks(self, diff_summary: dict) -> List[dict]:
        de = diff_summary.get("domain_evidence", {}) or {}
        part_diff = diff_summary.get("hardware_part_diff", {}) or {}

        tasks = []

        if de.get("wireless_wifi_bt_rf"):
            tasks.append({
                "id": "SW-001",
                "domain": "wireless_wifi_bt_rf",
                "task_type": "Device Tree / Driver Enablement",
                "title": "新增 WiFi/BT/RF 相關介面與驅動啟用評估",
                "rationale": "Phase 2 high-confidence evidence shows WiFi/BT/RF-related nets/rails; software must confirm host interface, supplies, GPIOs and drivers.",
                "evidence": de.get("wireless_wifi_bt_rf", [])[:40],
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "arch/arm64/boot/dts/freescale/<board>.dtsi",
                    "defconfig / kernel fragment",
                    "WiFi/BT module datasheet",
                ],
                "suggested_changes": [
                    "確認 WiFi/BT 晶片使用 SDIO/SPI/UART/PCIe 何種 host interface。",
                    "在 Device Tree 新增/更新 WiFi/BT 節點、reset-gpios、wakeup-gpios、interrupt-gpios。",
                    "將 WIFI_1V8/WIFI_3V3/WIFI_*_EN regulator 與模組 supplies 串接。",
                    "確認 rfkill、BT UART flow control、host-wake / device-wake GPIO polarity。",
                ],
                "kernel_configs": ["CONFIG_CFG80211", "CONFIG_MAC80211", "CONFIG_RFKILL", "CONFIG_BT", "CONFIG_BT_HCIUART"],
                "device_tree_nodes": ["&iomuxc", "reg_wifi_3v3", "reg_wifi_1v8", "wifi/bt module node"],
                "priority": "P1",
                "confidence": 0.8,
                "review_required": True,
                "estimated_effort_hours": 12,
            })

        if self._part_family_custom_only(part_diff, "BQ25180") or self._evidence_contains(diff_summary, ["BQ25180", "CHARGER", "BAT", "VBAT"]):
            tasks.append({
                "id": "SW-002",
                "domain": "battery_charger_power_supply",
                "task_type": "Battery Charger / Power Supply Review",
                "title": "新增/確認 BQ25180 battery charger 與電池/充電路徑支援",
                "rationale": "Custom-side evidence suggests charger/battery path support may be required.",
                "evidence": self._collect_matching_evidence(diff_summary, ["BQ25180", "CHARGER", "BAT", "VBAT", "PG", "CE"]),
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "Documentation/devicetree/bindings/power/supply/",
                    "drivers/power/supply/",
                ],
                "suggested_changes": [
                    "確認 BQ25180 I2C address、INT pin、CE/PG pin 是否接到 i.MX93 GPIO。",
                    "於對應 &i2c bus 新增 charger node，並補 pinctrl / interrupt-parent / interrupts。",
                    "新增 battery / usb power supply 關聯，確認 charging current/voltage 參數由 schematic/BOM 決定。",
                ],
                "kernel_configs": ["CONFIG_POWER_SUPPLY", "CONFIG_CHARGER_BQ2515X", "CONFIG_CHARGER_BQ25180"],
                "device_tree_nodes": ["&i2cX", "bq25180@<addr>", "battery", "charger"],
                "priority": "P1",
                "confidence": 0.72,
                "review_required": True,
                "estimated_effort_hours": 8,
            })

        if de.get("usb_typec"):
            tasks.append({
                "id": "SW-003",
                "domain": "usb_typec",
                "task_type": "Device Tree / Kernel Config",
                "title": "USB/Type-C/VBUS/OTG 設定檢查",
                "rationale": "USB/VBUS/Type-C evidence appears in the hardware diff; DTS role, VBUS and Type-C controller assumptions must be reviewed.",
                "evidence": de.get("usb_typec", [])[:40],
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "Documentation/devicetree/bindings/usb/",
                    "Documentation/devicetree/bindings/connector/usb-connector.yaml",
                ],
                "suggested_changes": [
                    "確認使用 &usbotg1 或 &usbotg2，設定 dr_mode = \"host\" / \"peripheral\" / \"otg\"。",
                    "若有 Type-C CC controller，新增 connector / tcpc / extcon / role-switch 相關 DT。",
                    "確認 VBUS regulator、over-current、ID/CC pinmux 與 wakeup 設定。",
                ],
                "kernel_configs": ["CONFIG_USB_DWC3", "CONFIG_USB_CHIPIDEA", "CONFIG_TYPEC", "CONFIG_USB_ROLE_SWITCH"],
                "device_tree_nodes": ["&usbotg1", "&usbotg2", "usb-c-connector", "vbus regulator"],
                "priority": "P1",
                "confidence": 0.72,
                "review_required": True,
                "estimated_effort_hours": 8,
            })

        if de.get("power_regulator_pmic"):
            pca_common = self._part_family_common(part_diff, "PCA9452")
            if pca_common:
                title = "確認共用 PCA9452 PMIC 的 regulator rail naming / supply mapping"
                rationale = "PCA9452 should not be treated as a newly changed PMIC; review rail naming and supply phandle mapping only."
                priority = "P3"
                confidence = 0.4
            else:
                title = "PMIC/regulator rails 與 supply mapping 差異檢查"
                rationale = "Power rail diff suggests regulator/supply mapping review is needed."
                priority = "P1"
                confidence = 0.72
            tasks.append({
                "id": "SW-004",
                "domain": "power_regulator_pmic",
                "task_type": "Regulator / Power Domain Review",
                "title": title,
                "rationale": rationale,
                "evidence": de.get("power_regulator_pmic", [])[:60],
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "Documentation/devicetree/bindings/regulator/",
                    "schematic/CAD power tree",
                ],
                "suggested_changes": [
                    "確認 PMIC/NVCC/BUCK/LDO rails 是命名差異、alias normalization，還是實際供電拓樸差異。",
                    "不要把 VDD_CORE_VH/VL/VM 直接當成 i.MX93 core rail rename；目前較應視為 WiFi/module-side power pin naming，需 CAD 確認來源與負載。",
                    "若 PMIC part number / I2C address 未變，只檢查 regulator-name、vin-supply、always-on、boot-on 與各 device supply phandle。",
                    "注意 Phase 2 power alias normalization 是 heuristic，需用 schematic/CAD 複核。",
                ],
                "kernel_configs": ["CONFIG_REGULATOR", "CONFIG_REGULATOR_FIXED_VOLTAGE", "CONFIG_REGULATOR_GPIO"],
                "device_tree_nodes": ["regulators", "fixed-regulator", "PCA9452 regulator nodes"],
                "priority": priority,
                "confidence": confidence,
                "review_required": True,
                "estimated_effort_hours": 6,
            })

        if de.get("storage_sd_emmc"):
            tasks.append({
                "id": "SW-005",
                "domain": "storage_sd_emmc",
                "task_type": "Device Tree / Pinmux Update",
                "title": "eMMC/SD/SDIO bus、電壓與 pinctrl 設定檢查",
                "rationale": "Storage-related nets indicate USDHC/eMMC/SDIO mapping should be checked conservatively.",
                "evidence": de.get("storage_sd_emmc", [])[:50],
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "Documentation/devicetree/bindings/mmc/",
                    "U-Boot board files for boot storage",
                ],
                "suggested_changes": [
                    "確認 &usdhc1/&usdhc2/&usdhc3 對應 eMMC、SD card 或 WiFi SDIO。",
                    "檢查 bus-width、non-removable、no-sd、no-sdio、vmmc-supply、vqmmc-supply。",
                    "依 schematic 調整 pinctrl drive strength / pull-up / speed mode。",
                    "Confirm eMMC part/capacity/bus-width before changing eMMC DTS properties.",
                ],
                "kernel_configs": ["CONFIG_MMC", "CONFIG_MMC_SDHCI_ESDHC_IMX"],
                "device_tree_nodes": ["&usdhc1", "&usdhc2", "&usdhc3", "&iomuxc"],
                "priority": "P2",
                "confidence": 0.68,
                "review_required": True,
                "estimated_effort_hours": 8,
            })

        if de.get("pcie"):
            # This will be downgraded by sanitizer unless host-side evidence is present.
            tasks.append({
                "id": "SW-006",
                "domain": "pcie",
                "task_type": "Device Tree / Kernel Config",
                "title": "PCIe interface enablement review",
                "rationale": "PCIE_* net labels appear in the diff; host-side connectivity must be proven before enabling PCIe.",
                "evidence": de.get("pcie", [])[:40],
                "files_to_check": [
                    "schematic/CAD connectivity review",
                    "WiFi/LGA module pinout",
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                ],
                "suggested_changes": [
                    "Do not enable PCIe until SoC host/controller-side routing is confirmed.",
                ],
                "kernel_configs": ["CONFIG_PCI", "CONFIG_PCIE_DW_PLAT", "CONFIG_PCI_IMX6"],
                "device_tree_nodes": ["&pcie", "&pcie_phy"],
                "priority": "P2",
                "confidence": 0.5,
                "review_required": True,
                "estimated_effort_hours": 4,
            })

        if de.get("debug_jtag_gpio_lga") or de.get("audio_pcm_i2s"):
            tasks.append({
                "id": "SW-007",
                "domain": "pinmux_gpio_lga_audio",
                "task_type": "Pinmux / GPIO / Connector Exposure",
                "title": "LGA/GPIO/JTAG/PCM/I2S 類外部介面 pinmux 與權限設計",
                "rationale": "GPIO/LGA/JTAG/PCM/I2S evidence indicates external pin exposure and pinmux review is needed.",
                "evidence": sorted(set(de.get("debug_jtag_gpio_lga", []) + de.get("audio_pcm_i2s", [])))[:60],
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "pinctrl groups",
                    "GPIO consumer drivers / userspace GPIO policy",
                ],
                "suggested_changes": [
                    "建立或更新 &iomuxc pinctrl group。",
                    "GPIO 若需預設狀態，使用 gpio-hog 或由對應 driver node 控制。",
                    "JTAG/DAP 通常不需 Linux driver，但需避免誤配置為衝突功能。",
                    "PCM/I2S/SAI 若接 audio/BT PCM，需建立 sound card 或 BT PCM routing task。",
                ],
                "kernel_configs": ["CONFIG_GPIOLIB", "CONFIG_PINCTRL_IMX93", "CONFIG_SND_SOC_FSL_SAI"],
                "device_tree_nodes": ["&iomuxc", "gpio-hog", "&saiX", "sound"],
                "priority": "P2",
                "confidence": 0.67,
                "review_required": True,
                "estimated_effort_hours": 10,
            })

        if de.get("camera_display_mipi_lvds"):
            tasks.append({
                "id": "SW-008",
                "domain": "camera_display_mipi_lvds",
                "task_type": "Feature Enable/Disable Review",
                "title": "確認 WNC 是否使用 MIPI/CSI/DSI/LVDS；未使用則停用相關節點",
                "rationale": "MIPI/CSI/DSI/LVDS labels appear in PDF-derived evidence, but this does not prove expanded display/camera usage. Confirm WNC board usage before enabling endpoints.",
                "evidence": de.get("camera_display_mipi_lvds", [])[:60],
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "Documentation/devicetree/bindings/display/",
                    "Documentation/devicetree/bindings/media/",
                ],
                "suggested_changes": [
                    "先確認 WNC 實際是否使用 CSI/DSI/LVDS；PDF net label 不等於功能已展開或已接 panel/camera。",
                    "若 WNC 未使用 CSI/DSI/LVDS，停用對應 DT nodes / endpoints，避免 driver probe timeout。",
                    "若只是 LGA/connector 外露，保留 review note 或 overlay 設計，不直接 enable panel/camera sensor。",
                    "檢查 assigned-clocks、ports/endpoints、reset-gpios、power supplies，但實作需等 panel/camera/bridge BOM 與 routing 確認。",
                ],
                "kernel_configs": ["CONFIG_DRM", "CONFIG_VIDEO_IMX", "CONFIG_MEDIA_SUPPORT"],
                "device_tree_nodes": ["&lcdif", "&mipi_dsi", "&mipi_csi", "panel", "camera sensor"],
                "priority": "P2",
                "confidence": 0.62,
                "review_required": True,
                "estimated_effort_hours": 10,
            })

        if de.get("ddr_memory"):
            tasks.append({
                "id": "SW-009",
                "domain": "ddr_memory",
                "task_type": "Bootloader DDR Init Review",
                "title": "LPDDR4/DDR topology 差異需確認 U-Boot/SPL DDR timing 與 memory training 設定",
                "rationale": "DDR-related topology labels are present. DDR init is primarily bootloader/SPL training, not Linux DTS unless memory size/carveout changes.",
                "evidence": de.get("ddr_memory", [])[:60],
                "files_to_check": [
                    "U-Boot/SPL DDR init table",
                    "DDR training parameters",
                    "arch/arm64/boot/dts/freescale/<board>.dts /memory node",
                ],
                "suggested_changes": [
                    "確認 WNC LPDDR4 vendor/part number、容量、rank、channel、DQ mapping。",
                    "比對 U-Boot/SPL DDR init table 與 schematic/CAD。",
                    "Linux memory node / reserved-memory 僅在容量或 carveout 改變時更新。",
                ],
                "kernel_configs": [],
                "device_tree_nodes": ["/memory", "reserved-memory"],
                "priority": "P2",
                "confidence": 0.6,
                "review_required": True,
                "estimated_effort_hours": 12,
            })

        if de.get("boot_reset_power_mgmt"):
            tasks.append({
                "id": "SW-010",
                "domain": "boot_reset_power_mgmt",
                "task_type": "Boot / Reset / Power Management Review",
                "title": "POR / Reset / Boot strap / PMIC power-management 設定檢查",
                "rationale": "Reset, ONOFF, PMIC request and boot strap nets may affect bootloader, wakeup or board porting notes. They do not automatically imply PCIe enablement.",
                "evidence": de.get("boot_reset_power_mgmt", [])[:60],
                "files_to_check": [
                    "arch/arm64/boot/dts/freescale/<board>.dts",
                    "U-Boot board config",
                    "drivers/power/reset/",
                    "board porting notes",
                ],
                "suggested_changes": [
                    "確認 POR/reset net 是否只是命名差異、connector/module pin exposure，或實際改線；不要僅依 removed/added label 下結論。",
                    "PMIC_RST_B / MX_POR_B 等 reset label 若出現在 diff 中，先回 schematic/CAD 確認連接與命名，不直接宣稱被移除或改接。",
                    "確認 PMIC_ON_REQ / PMIC_STBY_REQ / ONOFF 是否需在 DTS 中描述為 GPIO、wakeup-source 或 power key。",
                    "確認 boot strap 不一定需要 Linux 修改，但需更新 board porting note。",
                ],
                "kernel_configs": [],
                "device_tree_nodes": ["power key", "wakeup-source", "gpio-keys", "reset controller / PMIC reset review"],
                "priority": "P2",
                "confidence": 0.6,
                "review_required": True,
                "estimated_effort_hours": 6,
            })

        return tasks

    # ---------------------------------------------------------------------
    # LLM augmentation
    # ---------------------------------------------------------------------
    def _augment_with_llm(self, report: dict, kb_text: str, diff_summary: dict) -> dict:
        metadata = report.setdefault("analysis_metadata", {})
        base_tasks = deepcopy(report.get("software_tasks", []))

        compact_payload = {
            "diff_evidence_summary": diff_summary,
            "base_tasks": base_tasks,
            "instructions": "Return task_patches only. Do not duplicate tasks. Do not override evidence guardrails.",
        }

        system_prompt = """
You are a Senior Linux BSP and System Architect specializing in NXP i.MX93.
You will receive conservative rule-based software tasks generated from a PDF-derived hardware diff.
Return ONLY valid JSON.

Hard rules:
- Do not claim PMIC changed if the same PMIC family appears on both baseline and custom.
- PCA9452 must not be treated as a newly changed PMIC unless custom-only evidence proves it.
- Do not recommend enabling PCIe unless host-side SoC connection is explicitly evidenced.
- Connector/module pin names alone are not sufficient for PCIe enablement.
- Do not mention specific TCPC/eMMC part numbers unless they are custom-only evidence.
- LLM patches must not turn review-only or evidence-insufficient tasks into implementation tasks.
- Do not create a second task with the same domain/task_type/title as an existing task.
- If a reset/boot task contains PCIE_RST_L evidence, do not convert the reset/boot task into a PCIe task.
- Do not treat PCIE sideband signals (CLKREQ/RST/WAKE) as host-connected before PCIe lanes and SoC host-side evidence are confirmed.
- Do not claim VDD_CORE_VH/VL/VM are i.MX93 core/PCA9452 rail renames; treat them as WiFi/module-side power-pin naming until CAD confirms otherwise.
- Do not claim MIPI/CSI/DSI/LVDS expansion; phrase as WNC usage confirmation and disable unused nodes.
- Do not claim PMIC_RST_B or MX_POR_B were removed/reassigned without CAD evidence.
- Keep BQ25180 charger, PCA9452 regulator, and WiFi module tasks separated.

Expected JSON shape:
{
  "summary": "short summary",
  "task_patches": [
    {
      "id": "SW-001",
      "suggested_changes_add": ["optional additional review item"],
      "notes_add": ["optional note"]
    }
  ]
}
""".strip()

        user_prompt = (
            "Knowledge Base:\n"
            f"{kb_text[:6000]}\n\n"
            "Compact Evidence and Base Tasks:\n"
            f"{json.dumps(compact_payload, ensure_ascii=False)[:16000]}"
        )

        attempts = []
        first_finish = None

        try:
            print("  [LLM] 正在呼叫 Orion API 進行架構推理...")
            completion = self.client.chat.completions.create(
                model=Config.TEXT_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=4096,
            )
            choice = completion.choices[0]
            first_finish = getattr(choice, "finish_reason", None)
            content = getattr(choice.message, "content", None)
            parsed, err, recovered = self._parse_llm_json(content)
            attempts.append({
                "attempt": 1,
                "mode": "normal",
                "finish_reason": first_finish,
                "content_chars": len(content or ""),
                "parse_success": parsed is not None,
                "error": err,
                "partial_recovery": recovered,
            })

            if parsed is None:
                print("  [LLM] normal output 無法解析，改用 compact task_patches retry...")
                retry_prompt = (
                    "Return ONLY compact JSON in this exact form: "
                    "{\"summary\":\"...\",\"task_patches\":[{\"id\":\"SW-001\",\"suggested_changes_add\":[\"...\"]}]}\n"
                    "No markdown. No duplicated tasks. Do not add PCIe enablement without host-side evidence.\n\n"
                    f"Base task ids/titles: {json.dumps([(t.get('id'), t.get('domain'), t.get('title')) for t in base_tasks], ensure_ascii=False)}\n"
                    f"Evidence summary: {json.dumps(diff_summary, ensure_ascii=False)[:8000]}"
                )
                completion = self.client.chat.completions.create(
                    model=Config.TEXT_MODEL,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": retry_prompt},
                    ],
                    max_tokens=2048,
                )
                choice = completion.choices[0]
                finish = getattr(choice, "finish_reason", None)
                content = getattr(choice.message, "content", None)
                parsed, err, recovered = self._parse_llm_json(content, allow_patch_recovery=True)
                attempts.append({
                    "attempt": 2,
                    "mode": "compact_retry",
                    "finish_reason": finish,
                    "content_chars": len(content or ""),
                    "parse_success": parsed is not None,
                    "error": err,
                    "partial_recovery": recovered,
                })
                metadata["llm_retry_count"] = 1
                metadata["llm_finish_reason"] = finish
            else:
                metadata["llm_retry_count"] = 0
                metadata["llm_finish_reason"] = first_finish

            metadata["llm_first_finish_reason"] = first_finish
            metadata["llm_attempts"] = attempts

            if parsed is not None:
                patched_tasks = self._apply_task_patches(base_tasks, parsed.get("task_patches", []))
                patched_tasks = self._normalize_tasks(patched_tasks)
                patched_tasks = self._sanitize_tasks_against_evidence(patched_tasks, diff_summary)
                patched_tasks = self._normalize_tasks(patched_tasks)

                report["software_tasks"] = patched_tasks
                report["jira_tasks"] = self._to_jira_tasks(patched_tasks)
                report["summary"] = parsed.get("summary") or report.get("summary")
                metadata["analysis_mode"] = "llm_compact_retry" if len(attempts) > 1 else "llm_normal"
                metadata["fallback_used"] = False
                metadata["llm_parse_success"] = True
                metadata["llm_error"] = attempts[-1].get("error")
                metadata["llm_response_mode"] = "compact_retry_partial_recovery" if attempts[-1].get("partial_recovery") else attempts[-1].get("mode")
                metadata["llm_partial_recovery"] = bool(attempts[-1].get("partial_recovery"))
                if attempts[-1].get("partial_recovery"):
                    report["confidence_note"] = "Partial LLM task_patches were recovered; deterministic rule-based tasks remain the base."
                    report.setdefault("assumptions", []).append("LLM output was truncated; only complete task_patches were applied.")
            else:
                metadata["analysis_mode"] = "rule_based_fallback_after_llm_failure"
                metadata["fallback_used"] = True
                metadata["llm_parse_success"] = False
                metadata["llm_error"] = attempts[-1].get("error") if attempts else "No content"
                metadata["llm_response_mode"] = "fallback"

        except Exception as e:
            metadata["analysis_mode"] = "rule_based_fallback_after_llm_exception"
            metadata["fallback_used"] = True
            metadata["llm_parse_success"] = False
            metadata["llm_error"] = f"{type(e).__name__}: {e}"
            metadata["llm_attempts"] = attempts
            metadata["llm_response_mode"] = "fallback"
            print(f"⚠️ LLM 分析失敗，使用 rule-based fallback: {e}")

        return report

    def _parse_llm_json(self, content: Optional[str], allow_patch_recovery: bool = False) -> Tuple[Optional[dict], Optional[str], bool]:
        if not content:
            return None, "empty content", False
        text = content.strip()
        if text.startswith("```json"):
            text = text[7:]
        if text.startswith("```"):
            text = text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()

        try:
            return json.loads(text), None, False
        except Exception as e:
            if allow_patch_recovery:
                recovered = self._recover_task_patches_from_truncated_json(text)
                if recovered is not None:
                    return recovered, f"Recovered complete task_patches after {type(e).__name__}: {e}", True
            return None, f"{type(e).__name__}: {e}", False

    def _recover_task_patches_from_truncated_json(self, text: str) -> Optional[dict]:
        """Recover complete objects inside a truncated task_patches array."""
        idx = text.find("task_patches")
        if idx < 0:
            return None
        start = text.find("[", idx)
        if start < 0:
            return None

        patches = []
        i = start + 1
        while i < len(text):
            while i < len(text) and text[i] not in "{]":
                i += 1
            if i >= len(text) or text[i] == "]":
                break
            obj_start = i
            depth = 0
            in_str = False
            esc = False
            while i < len(text):
                ch = text[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                else:
                    if ch == '"':
                        in_str = True
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            candidate = text[obj_start:i + 1]
                            try:
                                patches.append(json.loads(candidate))
                            except Exception:
                                pass
                            i += 1
                            break
                i += 1
            else:
                break

        if not patches:
            return None
        return {
            "summary": "LLM compact retry output was partially recovered from truncated JSON.",
            "task_patches": patches,
        }

    def _apply_task_patches(self, tasks: List[dict], patches: Any) -> List[dict]:
        if not isinstance(patches, list):
            return tasks

        out = deepcopy(tasks)
        by_id = {t.get("id"): t for t in out if t.get("id")}

        # LLM patches may enrich tasks, but must not move a task across domains
        # or rename it into another topic.  Cross-domain/title mutations were the
        # root cause of WiFi tasks becoming charger tickets and PMIC tasks getting
        # PCIe wording.
        allowed_scalar = {
            "priority", "confidence", "review_required", "estimated_effort_hours",
        }
        allowed_list = {
            "evidence", "files_to_check", "suggested_changes", "kernel_configs",
            "device_tree_nodes", "dependencies", "acceptance_criteria", "notes",
        }

        for patch in patches:
            if not isinstance(patch, dict):
                continue
            tid = patch.get("id")
            if not tid or tid not in by_id:
                # Avoid LLM-created duplicate/free-form tasks.
                continue
            task = by_id[tid]

            for k, v in patch.items():
                if k == "id":
                    continue
                if k.endswith("_add"):
                    base_key = k[:-4]
                    if base_key in allowed_list:
                        current = task.get(base_key, [])
                        if not isinstance(current, list):
                            current = [current]
                        additions = v if isinstance(v, list) else [v]
                        task[base_key] = self._unique_list(current + additions)
                    continue
                if k in allowed_scalar:
                    task[k] = v
                elif k in allowed_list:
                    task[k] = self._unique_list(v if isinstance(v, list) else [v])

        return out

    # ---------------------------------------------------------------------
    # Evidence guardrails / sanitizer
    # ---------------------------------------------------------------------
    def _task_text_blob(self, task: dict) -> str:
        """Collect task text fields for conservative claim detection."""
        parts = []
        for key in ["id", "domain", "task_type", "title", "rationale", "description", "priority"]:
            val = task.get(key)
            if val:
                parts.append(str(val))

        for key in ["evidence", "files_to_check", "suggested_changes", "kernel_configs", "device_tree_nodes", "acceptance_criteria", "notes"]:
            val = task.get(key)
            if isinstance(val, list):
                parts.extend(str(x) for x in val if x is not None)
            elif val:
                parts.append(str(val))

        return "\n".join(parts).upper()

    def _is_pcie_explicit_task(self, task: dict) -> bool:
        domain = str(task.get("domain", "")).lower()
        title = str(task.get("title", "")).lower()
        task_type = str(task.get("task_type", "")).lower()
        if domain == "pcie":
            return True
        if domain == "connector_interface_review" and "pcie" in title:
            return True
        if "pcie" in title and any(k in task_type for k in ["device tree", "kernel", "enable", "review"]):
            return True
        return False

    def _is_pcie_implementation_task(self, task: dict) -> bool:
        """
        Return True only when the task is actually trying to enable/configure PCIe.
        Do NOT trigger just because evidence contains PCIE_RST_L.
        """
        if self._is_pcie_explicit_task(task):
            return True

        title = str(task.get("title", "")).lower()
        task_type = str(task.get("task_type", "")).lower()
        rationale = str(task.get("rationale", "")).lower()
        suggested = " ".join(str(x) for x in task.get("suggested_changes", [])).lower()
        nodes = " ".join(str(x) for x in task.get("device_tree_nodes", [])).lower()
        configs = " ".join(str(x) for x in task.get("kernel_configs", [])).upper()

        implementation_keywords = [
            "enable pcie",
            "pcie enable",
            "add pcie",
            "pcie node",
            "pcie controller",
            "pcie host",
            "pcie phy",
            "pcie wake",
            "pcie clkreq",
            "&pcie",
            "pcie_phy",
        ]

        combined = "\n".join([title, task_type, rationale, suggested, nodes]).lower()
        if any(k in combined for k in implementation_keywords):
            return True

        if "CONFIG_PCI" in configs or "CONFIG_PCIE" in configs:
            return True

        return False

    def _is_boot_reset_task(self, task: dict) -> bool:
        """Detect boot/reset/power-management review tasks."""
        domain = str(task.get("domain", "")).lower()
        text = self._task_text_blob(task)

        if domain in {"boot_reset_power_mgmt", "boot_reset_power_management", "power_reset_boot"}:
            return True

        boot_reset_tokens = [
            "BOOT_MODE",
            "BOOT STRAP",
            "POR",
            "RESET",
            "RST_N",
            "ONOFF",
            "PMIC_ON_REQ",
            "PMIC_STBY_REQ",
            "POWER KEY",
            "WAKEUP-SOURCE",
        ]
        return any(tok in text for tok in boot_reset_tokens)

    def _sanitize_non_pcie_task_pcie_claims(self, task: dict) -> dict:
        """
        For non-PCIe tasks, remove PCIe implementation/review boilerplate accidentally
        appended by LLM or sanitizer, but keep the original task.
        """
        pcie_boilerplate_phrases = [
            "Confirm PCIE_* nets are actually connected to a SoC host/controller before enabling any PCIe DTS node.",
            "If PCIE_* are only WiFi/LGA module pins or connector exposure, do not enable Linux PCIe controller.",
            "確認 PCIE_* nets 是否只存在於 WiFi/LGA module symbol 或 connector side。",
            "確認 i.MX93 SoC 端是否有實際 PCIe host/controller connection；若沒有，不要啟用 Linux PCIe node。",
            "若 PCIE_* 僅為 module pin exposure，記錄為硬體 capability / reserved pins，不建立 PCIe enablement task。",
            "Do not enable PCIe until SoC host/controller-side routing is confirmed.",
        ]

        suggested = task.get("suggested_changes", [])
        if isinstance(suggested, list):
            cleaned = []
            for item in suggested:
                s = str(item)
                if any(p in s for p in pcie_boilerplate_phrases):
                    continue
                cleaned.append(item)
            task["suggested_changes"] = cleaned

        configs = task.get("kernel_configs", [])
        if isinstance(configs, list):
            task["kernel_configs"] = [
                c for c in configs
                if not str(c).upper().startswith("CONFIG_PCIE")
                and str(c).upper() != "CONFIG_PCI"
                and str(c).upper() != "CONFIG_PCI_IMX6"
                and str(c).upper() != "CONFIG_PCIE_DW_PLAT"
            ]

        return task

    def _pcie_has_host_side_evidence(self, diff_summary: dict) -> bool:
        text = json.dumps(diff_summary, ensure_ascii=False).upper()
        return any(tok in text for tok in self.PCIE_HOST_SIDE_TOKENS)

    def _domain_token_count(self, task: dict, tokens: Iterable[str]) -> int:
        text_items = []
        for key in ["evidence", "device_tree_nodes", "kernel_configs", "title", "rationale", "task_type", "domain"]:
            val = task.get(key)
            if isinstance(val, list):
                text_items.extend(str(x) for x in val)
            elif val:
                text_items.append(str(val))
        text = "\n".join(text_items).upper()
        return sum(1 for tok in tokens if str(tok).upper() in text)

    def _is_wifi_dominant_task(self, task: dict) -> bool:
        wifi_tokens = ["WIFI", "WL_", "BT_", "BT", "RF", "ANT", "QCOM", "M.2_WIFI", "CFG80211", "MAC80211", "RFKILL"]
        charger_tokens = ["BQ25180", "CHARGER", "BATTERY", "VBAT", "POWER_SUPPLY", "Bq25180"]
        wifi_score = self._domain_token_count(task, wifi_tokens)
        charger_score = self._domain_token_count(task, charger_tokens)
        return wifi_score >= 3 and wifi_score > charger_score

    def _is_charger_dominant_task(self, task: dict) -> bool:
        charger_tokens = ["BQ25180", "CHARGER", "BATTERY", "VBAT", "POWER_SUPPLY", "bq25180@", "CONFIG_CHARGER"]
        wifi_tokens = ["WIFI", "WL_", "BT_", "BT", "RF", "ANT", "QCOM", "CFG80211", "MAC80211"]
        charger_score = self._domain_token_count(task, charger_tokens)
        wifi_score = self._domain_token_count(task, wifi_tokens)
        return charger_score >= 2 and charger_score >= wifi_score

    def _restore_wifi_task_identity(self, task: dict) -> dict:
        task["domain"] = "wireless_wifi_bt_rf"
        task["task_type"] = "Device Tree / Driver Enablement"
        task["title"] = "新增 WiFi/BT/RF 相關介面與驅動啟用評估"
        task["rationale"] = (
            "Phase 2 high-confidence evidence shows WiFi/BT/RF-related nets/rails; "
            "software must confirm host interface, supplies, GPIOs and drivers."
        )
        task["kernel_configs"] = self._unique_list([
            "CONFIG_CFG80211", "CONFIG_MAC80211", "CONFIG_RFKILL", "CONFIG_BT", "CONFIG_BT_HCIUART"
        ])
        task["device_tree_nodes"] = self._unique_list([
            "&iomuxc", "reg_wifi_3v3", "reg_wifi_1v8", "wifi/bt module node"
        ])
        base_suggestions = [
            "確認 WiFi/BT 晶片使用 SDIO/SPI/UART/PCIe 何種 host interface；目前需特別追蹤 SD3_* / USDHC3 是否為 WiFi SDIO host bus。",
            "若 SD3 用於 WiFi SDIO，更新 &usdhc3：non-removable、no-sd、keep-power-in-suspend、wakeup-source、vmmc/vqmmc supplies 與 pinctrl。",
            "在 Device Tree 新增/更新 WiFi/BT 節點、reset-gpios、wakeup-gpios、interrupt-gpios。",
            "將 WIFI_1V8/WIFI_3V3/WIFI_*_EN regulator 與模組 supplies 串接。",
            "確認 WL_WAKE_OUT、BT_WAKE_OUT、SDIO_HOST_WAKE/SDIO_DEV_WAKE polarity 與 interrupt/wakeup 設定。",
            "確認 rfkill、BT UART flow control、host-wake / device-wake GPIO polarity。",
        ]
        task["suggested_changes"] = self._unique_list(base_suggestions + task.get("suggested_changes", []))
        return task

    def _sanitize_cross_domain_content(self, task: dict) -> dict:
        """
        Remove LLM-added bullets that belong to another ticket/domain.
        This keeps each BSP ticket actionable and prevents charger/PMIC/WiFi/PCIe/
        reset/DDR topics from being mixed into one another.
        """
        domain = str(task.get("domain", "")).lower()

        banned_by_other_domain = []
        if domain not in {"pcie", "connector_interface_review"}:
            banned_by_other_domain += [
                "PCIE_", "PCIe controller", "PCIe node", "PCIe DTS", "root-complex",
                "host-side PCIe", "PCIe lane", "PCIe lanes", "dr_mode changes based on these sideband",
            ]
        if domain != "boot_reset_power_mgmt":
            banned_by_other_domain += [
                "BOOT_MODE", "RESET_n", "RST_N", "PMIC_RST_B", "MX_POR_B",
                "reset/boot task", "reset topology", "reset supervisor", "reset line reassignment",
                "ONOFF", "PMIC_ON_REQ", "PMIC_STBY_REQ",
            ]
        if domain != "ddr_memory":
            banned_by_other_domain += [
                "LPDDR", "DDR", "DRAM_", "byte-lane", "memory PHY", "DDR pinmux", "DDR timing",
                "memory training", "DRAM_CA", "DRAM_DQ", "DQS",
            ]
        if domain != "wireless_wifi_bt_rf":
            banned_by_other_domain += [
                "WiFi/BT", "WIFI_", "BT_UART", "BT_SPI", "BT_RF", "WL_", "RFKILL",
                "CFG80211", "MAC80211", "host-wake", "device-wake", "module part number and bus assignment",
            ]
        if domain != "battery_charger_power_supply":
            banned_by_other_domain += [
                "BQ25180", "bq25180@", "battery charger", "charger node", "charging current", "charging voltage",
                "CONFIG_CHARGER", "CONFIG_POWER_SUPPLY",
            ]
        if domain != "power_regulator_pmic":
            banned_by_other_domain += [
                "PCA9452", "PMIC regulator", "regulator rail naming", "regulator mapping",
                "regulator-name", "vin-supply", "always-on", "boot-on",
            ]
        if domain != "storage_sd_emmc":
            # WiFi SDIO host-side signals legitimately belong to the WiFi ticket too.
            if domain == "wireless_wifi_bt_rf":
                banned_by_other_domain += ["eMMC part", "MTFC", "EXT_CSD"]
            else:
                banned_by_other_domain += [
                    "eMMC part", "MTFC", "EXT_CSD", "bus-width", "usdhc", "USDHC", "SDIO_HOST_WAKE", "SDIO_DEV_WAKE", "SD3_",
                ]

        for key in ["suggested_changes", "notes", "acceptance_criteria"]:
            val = task.get(key)
            if isinstance(val, list):
                cleaned = []
                for item in val:
                    s = str(item)
                    if any(b.lower() in s.lower() for b in banned_by_other_domain):
                        continue
                    cleaned.append(item)
                task[key] = self._unique_list(cleaned)

        # Address sanitizer: do not hard-code 0x6b; WNC schematic may use 0x6a.
        if domain == "battery_charger_power_supply":
            def addr_clean(x: str) -> str:
                x = re.sub(r"bq25180@6b", "bq25180@<addr>", x, flags=re.I)
                x = re.sub(r"0x6b", "<addr>", x, flags=re.I)
                return x
            for key in ["suggested_changes", "device_tree_nodes", "files_to_check"]:
                val = task.get(key)
                if isinstance(val, list):
                    task[key] = self._unique_list([addr_clean(str(x)) for x in val])
            task["suggested_changes"] = self._unique_list(task.get("suggested_changes", []) + [
                "確認 BQ25180 I2C address；不要固定假設 0x6b，需依 schematic/BOM 確認可能的 0x6a/0x6b 或實際 strap/address。"
            ])

        return task

    def _sanitize_charger_task_mixing(self, task: dict) -> dict:
        """
        Keep BQ25180/charger ticket separated from PMIC regulator and WiFi module topics.

        Important: a WiFi task may receive an LLM-added charger bullet.  Do not
        convert the whole WiFi task into a charger ticket just because a suggested
        change contains "BQ25180".  Use evidence/config/domain dominance instead.
        """
        if self._is_wifi_dominant_task(task):
            task = self._restore_wifi_task_identity(task)
            return self._sanitize_cross_domain_content(task)

        if not self._is_charger_dominant_task(task):
            return self._sanitize_cross_domain_content(task)

        task["domain"] = "battery_charger_power_supply"
        task["task_type"] = "Battery Charger / Power Supply Review"
        task["title"] = "新增/確認 BQ25180 battery charger 與電池/充電路徑支援"
        task["rationale"] = "Custom-side evidence suggests BQ25180 charger/battery path support may be required."

        banned = [
            "PCA9452", "PMIC regulator mapping", "regulator rail naming", "WIFI/BT", "WiFi/BT",
            "WIFI_1V8", "WIFI_3V3", "BT_RF", "BT_UART", "WL_WAKE", "core voltage rail renaming",
            "PCIE_", "PCIe", "BOOT_MODE", "RESET_n", "RST_N", "DDR", "DRAM_", "LPDDR",
        ]
        for key in ["suggested_changes", "notes", "acceptance_criteria"]:
            val = task.get(key)
            if isinstance(val, list):
                task[key] = self._unique_list([x for x in val if not any(b.lower() in str(x).lower() for b in banned)])

        task["kernel_configs"] = self._unique_list([
            c for c in task.get("kernel_configs", [])
            if str(c).startswith("CONFIG_CHARGER") or str(c) == "CONFIG_POWER_SUPPLY"
        ] or ["CONFIG_POWER_SUPPLY", "CONFIG_CHARGER_BQ2515X", "CONFIG_CHARGER_BQ25180"])
        task["device_tree_nodes"] = self._unique_list([
            x for x in task.get("device_tree_nodes", [])
            if not any(b.lower() in str(x).lower() for b in ["pca9452", "wifi", "reg_wifi", "pcie", "usdhc"])
        ] or ["&i2cX", "bq25180@<addr>", "battery", "charger"])

        # Drop obviously unrelated evidence that may have leaked from debug/pinmux tasks.
        task["evidence"] = self._unique_list([
            e for e in task.get("evidence", [])
            if not self._matches_any_pattern(str(e), ["DAP_", "JTAG", "TRACE", "SWD", "PCIE_", "DRAM_", "LPDDR", "WIFI_", "BT_", "WL_"])
        ])

        task = self._sanitize_cross_domain_content(task)
        return task

    def _sanitize_wifi_core_voltage_claims(self, task: dict) -> dict:
        """
        VDD_CORE_VH/VL/VM in this WNC output is more likely WiFi/module-side
        power pin naming than i.MX93/PCA9452 core regulator rename.  Remove
        misleading regulator-update claims and replace with a review-only note.
        """
        patterns = [
            r"Review core voltage rail renaming.*?(?:\.|$)",
            r"VDD_CORE_V[HLM][^。\.]*PMIC[^。\.]*[。\.]?",
            r"VDD_CORE_V[HLM][^。\.]*regulator mapping[^。\.]*[。\.]?",
        ]
        replacement = "Treat VDD_CORE_VH/VL/VM as WiFi/module-side power pin naming until CAD proves otherwise; do not map them to i.MX93 core/PCA9452 regulator changes directly."

        for key in ["suggested_changes", "notes", "acceptance_criteria"]:
            val = task.get(key)
            if isinstance(val, list):
                out = []
                changed = False
                for item in val:
                    s_item = str(item)
                    ns = s_item
                    for pat in patterns:
                        ns2 = re.sub(pat, "", ns, flags=re.I)
                        if ns2 != ns:
                            changed = True
                        ns = ns2.strip()
                    if ns:
                        out.append(ns)
                if changed or any("VDD_CORE_V" in str(x) for x in val):
                    if task.get("domain") in {"wireless_wifi_bt_rf", "power_regulator_pmic"}:
                        out.append(replacement)
                task[key] = self._unique_list(out)
        return task

    def _sanitize_mipi_claims(self, task: dict) -> dict:
        """Avoid claiming expanded MIPI/LVDS usage from PDF-derived labels only."""
        banned_fragments = [
            "expanded display/camera",
            "expanded evidence",
            "4-lane",
            "four-lane",
            "before devicetree updates",
            "LVDS_D0..D3",
        ]
        for key in ["suggested_changes", "notes", "acceptance_criteria"]:
            val = task.get(key)
            if isinstance(val, list):
                task[key] = self._unique_list([x for x in val if not any(b.lower() in str(x).lower() for b in banned_fragments)])

        if task.get("domain") == "camera_display_mipi_lvds":
            task["title"] = "確認 WNC 是否使用 MIPI/CSI/DSI/LVDS；未使用則停用相關節點"
            task["rationale"] = (
                "MIPI/CSI/DSI/LVDS labels appear in PDF-derived evidence, but this does not prove "
                "expanded display/camera usage. Confirm WNC board usage before enabling endpoints."
            )
            base = [
                "先確認 WNC 實際是否使用 CSI/DSI/LVDS；PDF net label 不等於功能已展開或已接 panel/camera。",
                "若 WNC 未使用 CSI/DSI/LVDS，停用對應 DT nodes / endpoints，避免 driver probe timeout。",
                "若只是 LGA/connector 外露，保留 review note 或 overlay 設計，不直接 enable panel/camera sensor。",
                "檢查 assigned-clocks、ports/endpoints、reset-gpios、power supplies，但實作需等 panel/camera/bridge BOM 與 routing 確認。",
            ]
            task["suggested_changes"] = self._unique_list(base + task.get("suggested_changes", []))
        return task

    def _sanitize_reset_removed_claims(self, task: dict) -> dict:
        """Remove unsupported PMIC_RST_B/MX_POR_B removed/reassigned claims."""
        suspicious = ["PMIC_RST_B and MX_POR_B removed", "MX_POR_B removed", "PMIC_RST_B removed", "reset supervisor", "reset line reassignment"]
        replacement = "PMIC_RST_B / MX_POR_B 等 reset label 若出現在 diff 中，先回 schematic/CAD 確認連接與命名，不直接宣稱被移除、改接或新增 reset supervisor。"
        changed = False
        for key in ["suggested_changes", "notes", "acceptance_criteria"]:
            val = task.get(key)
            if isinstance(val, list):
                out = []
                for item in val:
                    if any(s.lower() in str(item).lower() for s in suspicious):
                        changed = True
                        continue
                    out.append(item)
                if changed and task.get("domain") == "boot_reset_power_mgmt":
                    out.append(replacement)
                task[key] = self._unique_list(out)
        return task

    def _update_emmc_part_diff_task(self, task: dict, part_diff: dict) -> dict:
        """If eMMC part difference exists, say so explicitly but keep action conservative."""
        if task.get("domain") != "storage_sd_emmc":
            return task
        baseline = [p for p in part_diff.get("baseline_parts", []) if "MTFC" in str(p).upper()]
        custom = [p for p in part_diff.get("custom_parts", []) if "MTFC" in str(p).upper()]
        if not custom:
            return task
        msg = (
            "eMMC part 差異已有 evidence："
            f"baseline={baseline or ['unknown']}，custom={custom}；"
            "請確認容量、bus-width、boot partition、EXT_CSD/timing mode 與 U-Boot/SPL 設定後，再決定 DTS 或 bootloader 修改。"
        )
        suggestions = [
            s for s in task.get("suggested_changes", [])
            if not ("before changing eMMC DTS properties" in str(s) and "part/capacity/bus-width" in str(s))
        ]
        suggestions.append(msg)
        task["suggested_changes"] = self._unique_list(suggestions)
        task["evidence"] = self._unique_list(task.get("evidence", []) + baseline + custom)
        return task

    def _sanitize_tasks_against_evidence(self, tasks: List[dict], diff_summary: dict) -> List[dict]:
        sanitized = []
        pcie_has_host_side_evidence = self._pcie_has_host_side_evidence(diff_summary)
        part_diff = diff_summary.get("hardware_part_diff", {}) or {}

        for original in tasks:
            task = deepcopy(original)
            is_pcie_impl = self._is_pcie_implementation_task(task)
            is_pcie_explicit = self._is_pcie_explicit_task(task)
            is_boot_reset = self._is_boot_reset_task(task)

            # PCIe guardrail:
            # Only downgrade tasks that are truly PCIe tasks. Do not downgrade a reset/boot
            # task only because evidence contains PCIE_RST_L.
            if is_pcie_impl and (not is_boot_reset or is_pcie_explicit) and not pcie_has_host_side_evidence:
                pcie_evidence = self._collect_matching_evidence(diff_summary, ["PCIE", "PCI_E"])
                if not pcie_evidence:
                    pcie_evidence = sorted(self.PCIE_CONNECTOR_ONLY_TOKENS)

                task["domain"] = "connector_interface_review"
                task["task_type"] = "Evidence Insufficient / Connector Pin Review"
                task["title"] = "WiFi/LGA module PCIE_* pins 是否實際接到 SoC host 的確認"
                task["rationale"] = (
                    "目前只看到 PCIE_* net label evidence，缺少 SoC host/controller-side "
                    "connectivity；不可直接推論為新增 PCIe host interface 或 Linux PCIe enablement。"
                )
                task["evidence"] = pcie_evidence[:40]
                task["priority"] = "P3"
                task["confidence"] = 0.35
                task["review_required"] = True
                task["kernel_configs"] = []
                task["device_tree_nodes"] = [
                    "schematic/CAD connectivity review",
                    "module connector pinout",
                ]
                task["suggested_changes"] = [
                    "確認 PCIE_* nets 是否只存在於 WiFi/LGA module symbol 或 connector side。",
                    "PCIE_CLKREQ_L / PCIE_RST_L / PCIE_WAKE_L 等 sideband 不可比 RX/TX/CLK lanes 更早視為 host-connected。",
                    "需同時確認 SoC host/controller 端與 PCIE_CLK/RX/TX lanes routing；若沒有，不要啟用 Linux PCIe node。",
                    "若 PCIE_* 僅為 module pin exposure，記錄為硬體 capability / reserved pins，不建立 PCIe enablement task。",
                    "Confirm PCIE sideband and lanes are actually connected to a SoC host/controller before enabling any PCIe DTS node.",
                    "If PCIE_* are only WiFi/LGA module pins or connector exposure, do not enable Linux PCIe controller.",
                ]
            else:
                # Non-PCIe tasks should not inherit PCIe boilerplate.
                task = self._sanitize_non_pcie_task_pcie_claims(task)

                # If a boot/reset task was accidentally classified as connector review, restore it.
                if is_boot_reset and task.get("domain") == "connector_interface_review" and not is_pcie_explicit:
                    task["domain"] = "boot_reset_power_mgmt"
                    task["task_type"] = "Boot / Reset / Power Management Review"
                    task["title"] = "POR / Reset / Boot strap / PMIC power-management 設定檢查"
                    task["priority"] = task.get("priority") or "P2"
                    try:
                        task["confidence"] = min(float(task.get("confidence", 0.6) or 0.6), 0.65)
                    except Exception:
                        task["confidence"] = 0.6
                    task["review_required"] = True

            task = self._sanitize_charger_task_mixing(task)
            task = self._sanitize_pmic_claims(task, part_diff)
            task = self._sanitize_typec_claims(task, part_diff)
            task = self._sanitize_emmc_claims(task, part_diff)
            task = self._update_emmc_part_diff_task(task, part_diff)
            task = self._sanitize_wifi_core_voltage_claims(task)
            task = self._sanitize_mipi_claims(task)
            task = self._sanitize_reset_removed_claims(task)
            task = self._sanitize_cross_domain_content(task)
            task = self._sanitize_kernel_configs(task)
            sanitized.append(task)

        sanitized = self._deduplicate_tasks(sanitized)
        sanitized = self._ensure_clean_required_tasks(sanitized, diff_summary)
        sanitized = self._deduplicate_tasks(sanitized)
        return sanitized

    def _sanitize_pmic_claims(self, task: dict, part_diff: dict) -> dict:
        # Do not rewrite charger ticket into a PMIC/regulator ticket.
        blob = self._task_text_blob(task)
        if task.get("domain") == "battery_charger_power_supply" or "BQ25180" in blob or "CHARGER" in blob:
            return task
        if not self._part_family_common(part_diff, "PCA9452"):
            return task

        text = self._task_text_blob(task)
        if "PCA9452" not in text and "PMIC" not in text:
            return task

        banned_patterns = [
            r"PMIC\s+changed\s+to\s+PCA9452",
            r"new\s+PCA9452",
            r"changed\s+to\s+PCA9452",
            r"Update\s+regulator\s+nodes\s+to\s+PCA9452\s+outputs",
        ]

        def clean_string(s: str) -> str:
            out = s
            for pat in banned_patterns:
                out = re.sub(pat, "", out, flags=re.I)
            return re.sub(r"\s{2,}", " ", out).strip()

        for key in ["title", "rationale", "description"]:
            if task.get(key):
                task[key] = clean_string(str(task[key]))

        for key in ["suggested_changes", "notes", "acceptance_criteria"]:
            val = task.get(key)
            if isinstance(val, list):
                cleaned = []
                for item in val:
                    s = clean_string(str(item))
                    if not s:
                        continue
                    if re.search(r"PMIC\s+changed|new\s+PCA9452|changed\s+to\s+PCA9452|Update\s+regulator\s+nodes\s+to\s+PCA9452\s+outputs", s, re.I):
                        continue
                    cleaned.append(s)
                task[key] = self._unique_list(cleaned)

        if task.get("domain") == "power_regulator_pmic":
            task["title"] = "確認共用 PCA9452 PMIC 的 regulator rail naming / supply mapping"
            task["priority"] = "P3"
            task["confidence"] = min(float(task.get("confidence", 0.4) or 0.4), 0.72)
            msg = "Review existing PCA9452 regulator mapping against WNC rail names; do not treat PCA9452 as a newly changed PMIC."
            task["suggested_changes"] = self._unique_list((task.get("suggested_changes") or []) + [msg])

        return task

    def _sanitize_typec_claims(self, task: dict, part_diff: dict) -> dict:
        if self._part_family_custom_only(part_diff, "PTN5110"):
            return task

        def repl(s: str) -> str:
            return re.sub(r"PTN5110", "a Type-C/TCPC controller", s, flags=re.I)

        for key in ["title", "rationale", "description"]:
            if task.get(key):
                task[key] = repl(str(task[key]))
        for key in ["suggested_changes", "evidence", "device_tree_nodes", "files_to_check"]:
            val = task.get(key)
            if isinstance(val, list):
                task[key] = [repl(str(x)) for x in val]
        return task

    def _sanitize_emmc_claims(self, task: dict, part_diff: dict) -> dict:
        part = "MTFC32GBCAQTC-IT_BGA153"
        if self._part_family_custom_only(part_diff, part):
            return task

        replacement = "Confirm eMMC part/capacity/bus-width before changing eMMC DTS properties."
        for key in ["suggested_changes", "notes", "acceptance_criteria"]:
            val = task.get(key)
            if isinstance(val, list):
                out = []
                changed = False
                for item in val:
                    s = str(item)
                    if part in s or "Update eMMC node for" in s:
                        if replacement not in out:
                            out.append(replacement)
                        changed = True
                    else:
                        out.append(item)
                if changed and replacement not in out:
                    out.append(replacement)
                task[key] = self._unique_list(out)
        return task

    def _sanitize_kernel_configs(self, task: dict) -> dict:
        configs = task.get("kernel_configs", [])
        if not isinstance(configs, list):
            configs = []
        task["kernel_configs"] = self._unique_list([c for c in configs if self.VALID_CONFIG_RE.match(str(c).strip())])
        return task

    def _collect_all_string_names(self, obj: Any, limit: int = 20000) -> List[str]:
        """Collect string-like names from a nested diff_summary without flattening dict repr noise."""
        out: List[str] = []

        def add(x: Any) -> None:
            if x is None:
                return
            if isinstance(x, (str, int, float)):
                v = str(x).strip()
                if v and len(v) <= 120:
                    out.append(v)

        def walk(x: Any) -> None:
            if len(out) >= limit:
                return
            if isinstance(x, dict):
                for k, v in x.items():
                    lk = str(k).lower()
                    if lk in {"name", "net_name", "rail", "part", "part_number", "id", "ref", "label"}:
                        add(v)
                    elif isinstance(v, (str, int, float)) and any(t in lk for t in ["name", "net", "rail", "part", "label", "evidence"]):
                        add(v)
                    walk(v)
            elif isinstance(x, list):
                for i in x[:2000]:
                    walk(i)
            else:
                add(x)

        walk(obj)
        return self._unique_list(out)

    def _matches_any_pattern(self, name: str, patterns: Iterable[str]) -> bool:
        n = str(name).upper()
        for pat in patterns:
            p = str(pat).upper()
            if p.startswith("RE:"):
                if re.search(pat[3:], str(name), flags=re.I):
                    return True
            elif p in n:
                return True
        return False

    def _collect_evidence_patterns(self, diff_summary: dict, include: Iterable[str], exclude: Iterable[str] = (), max_items: int = 80) -> List[str]:
        names = self._collect_all_string_names(diff_summary)
        inc = list(include)
        exc = list(exclude)
        picked = []
        for n in names:
            if not self._matches_any_pattern(n, inc):
                continue
            if exc and self._matches_any_pattern(n, exc):
                continue
            picked.append(str(n))
        return sorted(self._unique_list(picked))[:max_items]

    def _collect_wifi_host_evidence(self, diff_summary: dict) -> List[str]:
        patterns = [
            "WIFI_", "WL_", "BT_", "BT_WAKE_OUT", "WL_WAKE_OUT", "BT_WAKEUP_HOST", "HOST_WAKEUP_BT",
            "SDIO_HOST_WAKE", "SDIO_DEV_WAKE", "SDIO_DEVICE_WAKE",
            "SD3_", "USDHC3", "RE:(^|_)SD3_(CLK|CMD|DATA[0-3]|D[0-3]|RESET|CD|WP)",
            "M.2_WIFI", "QCOM", "ANT", "RF",
        ]
        exclude = ["PCIE_", "DNU_", "NC_", "RFU"]
        return self._collect_evidence_patterns(diff_summary, patterns, exclude, max_items=80)

    def _collect_charger_evidence(self, diff_summary: dict) -> List[str]:
        patterns = [
            "BQ25180", "BQ25180YBGR", "CHARGER", "VBAT", "VUSB1_VBUS_5V", "USB1_VBUS", "VBUS1",
            "I2C1_SCL_B", "I2C1_SDA_B", "I2C1_SCL", "I2C1_SDA", "BAT", "CE", "PG", "INT",
        ]
        # Avoid broad debug/JTAG matches and unrelated generic pins.
        exclude = ["DAP_", "JTAG", "TRACE", "SWD", "BOOT_MODE", "PCIE_", "DRAM_", "LPDDR", "WIFI_", "BT_", "WL_"]
        ev = self._collect_evidence_patterns(diff_summary, patterns, exclude, max_items=60)
        # Prefer the concrete evidence the schematic is expected to expose; keep if present.
        preferred_order = ["BQ25180", "BQ25180YBGR", "I2C1_SCL_B", "I2C1_SDA_B", "VUSB1_VBUS_5V", "VBAT", "BAT"]
        ev = sorted(ev, key=lambda x: (0 if any(p in x.upper() for p in preferred_order) else 1, x))
        return ev

    def _collect_storage_evidence(self, diff_summary: dict) -> List[str]:
        patterns = [
            "EMMC", "eMMC", "MTFC", "USDHC", "SDIO", "SD3_", "SD2_", "SD1_", "NVCC_SD",
            "VDD_EMMC", "RE:(^|_)SD[123]_(CLK|CMD|DATA[0-7]|D[0-7]|STROBE|RESET|CD|WP)",
        ]
        exclude = ["PCIE_", "DAP_", "JTAG", "DRAM_", "LPDDR", "DQS"]
        return self._collect_evidence_patterns(diff_summary, patterns, exclude, max_items=90)

    def _build_clean_wifi_task(self, diff_summary: dict, task_id: str = "SW-001") -> dict:
        evidence = self._collect_wifi_host_evidence(diff_summary)
        if not evidence:
            evidence = (diff_summary.get("domain_evidence", {}) or {}).get("wireless_wifi_bt_rf", [])
        return self._restore_wifi_task_identity({
            "id": task_id,
            "domain": "wireless_wifi_bt_rf",
            "evidence": evidence[:60],
            "files_to_check": [
                "arch/arm64/boot/dts/freescale/<board>.dts",
                "arch/arm64/boot/dts/freescale/<board>.dtsi",
                "defconfig / kernel fragment",
                "WiFi/BT module datasheet",
            ],
            "priority": "P1",
            "confidence": 0.8,
            "review_required": True,
            "estimated_effort_hours": 12,
        })

    def _build_clean_charger_task(self, diff_summary: dict, task_id: str = "SW-002") -> dict:
        evidence = self._collect_charger_evidence(diff_summary)
        return {
            "id": task_id,
            "domain": "battery_charger_power_supply",
            "task_type": "Battery Charger / Power Supply Review",
            "title": "新增/確認 BQ25180 battery charger 與電池/充電路徑支援",
            "rationale": "Custom-side evidence suggests BQ25180 charger/battery path support may be required.",
            "evidence": evidence,
            "files_to_check": [
                "arch/arm64/boot/dts/freescale/<board>.dts",
                "Documentation/devicetree/bindings/power/supply/",
                "drivers/power/supply/",
            ],
            "suggested_changes": [
                "確認 BQ25180 I2C bus、I2C address、INT pin、CE/PG pin 是否接到 i.MX93 GPIO。",
                "於對應 &i2c bus 新增 charger node，例如 bq25180@<addr>，並補 pinctrl / interrupt-parent / interrupts。",
                "確認 BQ25180 I2C address；不要固定假設 0x6b，需依 schematic/BOM 確認可能的 0x6a/0x6b 或實際 strap/address。",
                "新增 battery / usb power supply 關聯，確認 charging current/voltage 參數由 schematic/BOM 決定。",
            ],
            "kernel_configs": ["CONFIG_POWER_SUPPLY", "CONFIG_CHARGER_BQ2515X", "CONFIG_CHARGER_BQ25180"],
            "device_tree_nodes": ["&i2cX", "bq25180@<addr>", "battery", "charger"],
            "priority": "P1",
            "confidence": 0.72,
            "review_required": True,
            "estimated_effort_hours": 8,
        }

    def _build_clean_storage_task(self, diff_summary: dict, task_id: str = "SW-005") -> dict:
        part_diff = diff_summary.get("hardware_part_diff", {}) or {}
        baseline = [p for p in part_diff.get("baseline_parts", []) if "MTFC" in str(p).upper()]
        custom = [p for p in part_diff.get("custom_parts", []) if "MTFC" in str(p).upper()]
        evidence = self._collect_storage_evidence(diff_summary)
        evidence = self._unique_list(evidence + baseline + custom)
        return {
            "id": task_id,
            "domain": "storage_sd_emmc",
            "task_type": "Device Tree / Pinmux / Bootloader Review",
            "title": "eMMC / SD / SDIO / USDHC bus mapping 與 WNC eMMC part 差異確認",
            "rationale": (
                "WNC eMMC part appears different and SD3/USDHC3 may be used for WiFi SDIO; "
                "track storage and WiFi-SDIO mapping independently from generic pinmux tasks."
            ),
            "evidence": evidence[:90],
            "files_to_check": [
                "arch/arm64/boot/dts/freescale/<board>.dts",
                "arch/arm64/boot/dts/freescale/<board>.dtsi",
                "Documentation/devicetree/bindings/mmc/",
                "U-Boot board files / SPL eMMC boot settings",
                "schematic/CAD eMMC and WiFi SDIO pages",
            ],
            "suggested_changes": [
                f"eMMC part 差異已有 evidence：baseline={baseline or ['unknown']}，custom={custom or ['unknown']}；請確認容量、bus-width、boot partition、EXT_CSD/timing mode 與 U-Boot/SPL 設定後，再決定 DTS 或 bootloader 修改。",
                "確認 &usdhc1/&usdhc2/&usdhc3 分別對應 eMMC、SD card 或 WiFi SDIO。",
                "若 SD3/USDHC3 用於 WiFi SDIO，於 WiFi ticket 與 storage ticket 同步追蹤 &usdhc3 pinctrl、non-removable、no-sd、keep-power-in-suspend、wakeup-source。",
                "檢查 VDD_EMMC/NVCC_SD*/vqmmc/vmmc 供電與 1.8V/3.3V switching 是否符合 schematic。",
                "依 schematic/CAD 調整 pinctrl drive strength / pull-up / speed mode；不要僅依 PDF label 自動更改 boot source。",
            ],
            "kernel_configs": ["CONFIG_MMC", "CONFIG_MMC_SDHCI", "CONFIG_MMC_SDHCI_PLTFM", "CONFIG_MMC_SDHCI_ESDHC_IMX"],
            "device_tree_nodes": ["&usdhc1", "&usdhc2", "&usdhc3", "&iomuxc"],
            "priority": "P1" if custom else "P2",
            "confidence": 0.76 if custom else 0.65,
            "review_required": True,
            "estimated_effort_hours": 10,
        }

    def _ensure_clean_required_tasks(self, tasks: List[dict], diff_summary: dict) -> List[dict]:
        """Ensure WiFi, charger and storage remain separate clean tickets after LLM patching."""
        out = list(tasks)
        de = diff_summary.get("domain_evidence", {}) or {}
        part_diff = diff_summary.get("hardware_part_diff", {}) or {}
        has_wifi_evidence = bool(self._collect_wifi_host_evidence(diff_summary) or de.get("wireless_wifi_bt_rf"))
        has_charger_evidence = bool(self._collect_charger_evidence(diff_summary)) or self._evidence_contains(diff_summary, ["BQ25180", "BQ25180YBGR", "VBAT", "VUSB1_VBUS_5V"])
        has_storage_evidence = bool(
            self._collect_storage_evidence(diff_summary)
            or [p for p in part_diff.get("custom_parts", []) if "MTFC" in str(p).upper()]
            or de.get("storage_sd_emmc")
        )

        wifi_indices = [i for i, t in enumerate(out) if t.get("domain") == "wireless_wifi_bt_rf" or self._is_wifi_dominant_task(t)]
        if has_wifi_evidence:
            clean_wifi = self._build_clean_wifi_task(diff_summary, "SW-001")
            if wifi_indices:
                i = wifi_indices[0]
                # Preserve priority/confidence if the existing task was manually tuned, but refresh evidence/content.
                clean_wifi["priority"] = out[i].get("priority", clean_wifi["priority"])
                clean_wifi["confidence"] = max(float(out[i].get("confidence", 0) or 0), float(clean_wifi["confidence"]))
                out[i] = self._sanitize_cross_domain_content(clean_wifi)
            else:
                out.insert(0, clean_wifi)

        charger_indices = [i for i, t in enumerate(out) if t.get("domain") == "battery_charger_power_supply" or self._is_charger_dominant_task(t)]
        if has_charger_evidence:
            clean_charger = self._build_clean_charger_task(diff_summary, "SW-002")
            if charger_indices:
                i = charger_indices[0]
                clean_charger["priority"] = out[i].get("priority", clean_charger["priority"])
                clean_charger["confidence"] = max(float(out[i].get("confidence", 0) or 0), float(clean_charger["confidence"]))
                out[i] = self._sanitize_cross_domain_content(clean_charger)
            else:
                out.append(clean_charger)

        storage_indices = [i for i, t in enumerate(out) if t.get("domain") == "storage_sd_emmc"]
        if has_storage_evidence:
            clean_storage = self._build_clean_storage_task(diff_summary, "SW-005")
            if storage_indices:
                i = storage_indices[0]
                clean_storage["priority"] = out[i].get("priority", clean_storage["priority"])
                clean_storage["confidence"] = max(float(out[i].get("confidence", 0) or 0), float(clean_storage["confidence"]))
                out[i] = self._sanitize_cross_domain_content(clean_storage)
            else:
                # Insert after charger if possible, otherwise after WiFi.
                insert_at = 2
                out.insert(min(insert_at, len(out)), clean_storage)

        return out

    def _deduplicate_tasks(self, tasks: List[dict]) -> List[dict]:
        """
        Conservative final dedup.
        Prefer task with richer evidence/suggested_changes when same domain/type/title.
        """
        deduped: Dict[Tuple[str, str, str], dict] = {}
        order: List[Tuple[str, str, str]] = []

        for task in tasks:
            domain = str(task.get("domain", "")).strip().lower()
            task_type = str(task.get("task_type", "")).strip().lower()
            title = str(task.get("title", "")).strip().lower()
            key = (domain, task_type, title)

            if key not in deduped:
                deduped[key] = task
                order.append(key)
                continue

            old = deduped[key]
            def quality_score(x: dict) -> int:
                score = len(x.get("evidence", []) or []) + len(x.get("suggested_changes", []) or []) + len(x.get("device_tree_nodes", []) or [])
                if x.get("domain") == "wireless_wifi_bt_rf" and self._is_wifi_dominant_task(x):
                    score += 100
                if x.get("domain") == "battery_charger_power_supply" and self._is_charger_dominant_task(x) and not self._is_wifi_dominant_task(x):
                    score += 100
                return score

            old_score = quality_score(old)
            new_score = quality_score(task)
            if new_score > old_score:
                deduped[key] = task

        return [deduped[k] for k in order]

    # ---------------------------------------------------------------------
    # Utility / normalization
    # ---------------------------------------------------------------------
    def _normalize_report(self, report: dict, diff_summary: dict) -> dict:
        report["software_tasks"] = self._normalize_tasks(report.get("software_tasks", []))
        report["software_tasks"] = self._sanitize_tasks_against_evidence(report["software_tasks"], diff_summary)
        report["software_tasks"] = self._normalize_tasks(report["software_tasks"])
        report["jira_tasks"] = self._to_jira_tasks(report["software_tasks"])
        return report

    def _normalize_tasks(self, tasks: List[dict]) -> List[dict]:
        normalized = []
        for idx, t in enumerate(tasks, 1):
            task = deepcopy(t)
            task["id"] = task.get("id") or f"SW-{idx:03d}"
            for list_key in ["evidence", "files_to_check", "suggested_changes", "kernel_configs", "device_tree_nodes", "dependencies", "acceptance_criteria"]:
                val = task.get(list_key, [])
                if val is None:
                    val = []
                if not isinstance(val, list):
                    val = [val]
                task[list_key] = self._unique_list([str(x) for x in val if str(x).strip()])

            task["kernel_configs"] = [c for c in task.get("kernel_configs", []) if self.VALID_CONFIG_RE.match(c)]
            task["priority"] = task.get("priority") or "P2"
            try:
                task["confidence"] = round(float(task.get("confidence", 0.5)), 2)
            except Exception:
                task["confidence"] = 0.5
            task["review_required"] = bool(task.get("review_required", True))
            task["dependencies"] = task.get("dependencies", [])
            task["estimated_effort_hours"] = int(task.get("estimated_effort_hours", 4) or 4)

            if not task.get("acceptance_criteria"):
                task["acceptance_criteria"] = [
                    "Device Tree builds without dtc warnings introduced by this change.",
                    "Kernel boots and related driver probe logs are checked on target board.",
                    "Pinmux and power rail assumptions are reviewed against schematic/CAD source before sign-off.",
                ]
            normalized.append(task)

        # Preserve order but renumber only missing/duplicate IDs if needed.
        seen_ids = set()
        for idx, task in enumerate(normalized, 1):
            tid = task.get("id")
            if not tid or tid in seen_ids:
                task["id"] = f"SW-{idx:03d}"
            seen_ids.add(task["id"])
        return normalized

    def _to_jira_tasks(self, tasks: List[dict]) -> List[dict]:
        jira = []
        for task in tasks:
            desc_parts = []
            if task.get("rationale"):
                desc_parts.append(f"Rationale: {task['rationale']}")
            if task.get("evidence"):
                desc_parts.append("Evidence: " + ", ".join(task.get("evidence", [])[:20]))
            if task.get("suggested_changes"):
                desc_parts.append("Suggested changes:\n- " + "\n- ".join(task.get("suggested_changes", [])))
            jira.append({
                "task_type": task.get("task_type", "Software Impact Review"),
                "title": task.get("title", task.get("id", "Software task")),
                "description": "\n\n".join(desc_parts),
                "estimated_effort_hours": task.get("estimated_effort_hours", 4),
                "priority": task.get("priority"),
                "source_task_id": task.get("id"),
            })
        return jira

    def _unique_list(self, items: Iterable[Any]) -> List[Any]:
        seen = set()
        out = []
        for item in items or []:
            key = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, (dict, list)) else str(item)
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
        return out

    def _evidence_contains(self, diff_summary: dict, tokens: Iterable[str]) -> bool:
        text = json.dumps(diff_summary, ensure_ascii=False).upper()
        return any(str(t).upper() in text for t in tokens)

    def _collect_matching_evidence(self, diff_summary: dict, tokens: Iterable[str]) -> List[str]:
        tokens_u = [str(t).upper() for t in tokens]
        names = []
        de = diff_summary.get("domain_evidence", {}) or {}
        for vals in de.values():
            if isinstance(vals, list):
                names.extend(vals)
        for section in ["high_confidence", "review_required", "power_rail_diff"]:
            v = diff_summary.get(section, {}) or {}
            if isinstance(v, dict):
                for vals in v.values():
                    if isinstance(vals, list):
                        names.extend(vals)
        return sorted({str(n) for n in names if any(tok in str(n).upper() for tok in tokens_u)})

    def _part_family_common(self, part_diff: dict, keyword: str) -> bool:
        kw = keyword.upper()
        baseline = [str(x).upper() for x in part_diff.get("baseline_parts", [])]
        custom = [str(x).upper() for x in part_diff.get("custom_parts", [])]
        common = [str(x).upper() for x in part_diff.get("common_parts", [])]

        if kw in [x.upper() for x in self.KNOWN_NOT_NEW_PMIC_FAMILIES]:
            # Conservative project-specific guardrail: PCA9452 is known-not-new in this EVK/WNC comparison.
            return True

        return any(kw in x for x in common) or (any(kw in x for x in baseline) and any(kw in x for x in custom))

    def _part_family_custom_only(self, part_diff: dict, keyword: str) -> bool:
        kw = keyword.upper()
        custom_only = [str(x).upper() for x in part_diff.get("custom_only_parts", [])]
        return any(kw in x for x in custom_only)
