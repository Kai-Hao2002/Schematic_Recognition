import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from deepdiff import DeepDiff


class _FallbackNetLabelFilter:
    """Small fallback filter used only when phase1 net_label_filter.py is not available."""

    STOPWORDS = {
        "size", "model", "name", "part", "number", "sheet", "date", "rev", "revision",
        "drawn", "checked", "approved", "author", "project", "title", "document", "page",
        "hugo", "hanbin", "miracle", "december", "january", "february", "march", "april",
        "may", "june", "july", "august", "september", "october", "november",
        "power", "default", "output", "setting", "settings", "max", "min", "via", "register",
        "need", "address", "bit", "powered", "from", "present", "fast", "charging",
        "terminal", "only", "tested", "reserve", "reserved", "used", "cold", "reset",
        "external", "pull", "needed", "first", "time", "ramping", "are", "about",
        "strong", "voltage", "monitor", "battery", "regarding", "crystal", "for", "single",
        "ended", "bypass", "provide", "clock", "then", "pin", "has", "left", "floating",
        "node", "will", "internally", "biased", "boot", "mode", "configuration",
        "serial", "downloader", "with", "discoverable", "parameters", "infinite", "loop",
        "test", "module", "and", "impedance", "shown", "noise", "including", "converter",
        "change", "current", "measurement", "supply", "held", "ramp", "duration", "must",
        "not", "exceed", "data", "control", "blockid",
    }
    EXACT_ACCEPT = {
        "GND", "AGND", "DGND", "PGND", "SGND", "GNDA", "GNDD", "GND_RF",
        "VBAT", "VBUS", "VSYS", "VIN", "VOUT", "VREF", "VDDA", "VSSA", "VINT", "SYS", "BAT",
        "SDA", "SCL", "SDAH", "SCLH", "SBU1", "SBU2", "CC1", "CC2", "DP", "DN", "D+", "D-",
        "THERM", "TS/MR", "INT", "IRQ", "RESET", "RST", "EN", "PG", "PWRON", "ONOFF",
        "SWIN", "EPAD",
    }
    PREFIXES = (
        "VDD", "VCC", "VBAT", "VBUS", "VSYS", "VIN", "VOUT", "VREF", "NVCC", "PVDD", "AVDD", "DVDD",
        "BUCK", "LDO", "LPD4", "LPDDR", "GPIO", "UART", "I2C", "SPI", "SD", "SDIO", "EMMC", "USB",
        "ETH", "ENET", "CAN", "MIPI", "CSI", "DSI", "LVDS", "JTAG", "PCM", "I2S", "SAI", "PDM", "PWM",
        "WDOG", "BOOT", "POR", "RESET", "RST", "PMIC", "RTC", "XTAL", "CLK", "REF", "OSC", "DRAM",
        "DDR", "DQ", "DQS", "DMI", "CA", "CKE", "CK", "CS", "ODT", "ANT", "RF", "WL", "BT", "WLAN",
        "COEX", "WAKE", "HOST", "IRQ", "INT", "ONOFF", "AON", "LGA",
    )
    VALUE_RE = re.compile(
        r"^(?:\d+(?:\.\d+)?(?:V(?:/\d+(?:\.\d+)?(?:MA|A))?|UF|NF|PF|UH|NH|MH|OHM|KOHM|MOHM)|"
        r"\d+(?:\.\d+)?(?:R|K|M)?R?\d*[FJ%]?|[23]B[01]+|0X[0-9A-F]+|\d+-?BIT|DNP.*|DNF.*)$",
        re.I,
    )

    @classmethod
    def is_probable_net_label(cls, text: Any, **_: Any) -> Tuple[bool, str]:
        s = str(text or "").strip().strip("`'\" ,;:()[]{}<>")
        if len(s) < 2 or len(s) > 80:
            return False, "too_short_or_long"
        if any(ch.isspace() for ch in s):
            return False, "contains_whitespace"
        lower = s.lower().strip("._-/+#")
        upper = s.upper()
        if lower in cls.STOPWORDS:
            return False, "stopword"
        if cls.VALUE_RE.fullmatch(s) or re.fullmatch(r"\d+", s):
            return False, "value_or_number"
        if upper in cls.EXACT_ACCEPT:
            return True, "exact"
        if s.isalpha() and not s.isupper():
            return False, "plain_word"
        if not re.fullmatch(r"[A-Za-z0-9_+./#\-]+", s):
            return False, "bad_chars"
        has_digit = any(ch.isdigit() for ch in s)
        has_sep = any(ch in s for ch in "_/.+-#")
        if any(upper.startswith(p) for p in cls.PREFIXES) and (has_digit or has_sep):
            return True, "prefix"
        if ("_" in s or has_digit) and re.search(r"[A-Z]{2,}|[A-Z]+\d|\d[A-Z]", s):
            return True, "schematic_token"
        return False, "not_net"


try:
    # 若你已把 net_label_filter.py 放到 src/phase1_digitize，會優先使用它。
    from src.phase1_digitize.net_label_filter import NetLabelFilter  # type: ignore
except Exception:  # pragma: no cover
    NetLabelFilter = _FallbackNetLabelFilter


class NetlistDiffer:
    """
    Phase 2: flatten page-level PDF-derived netlists and compare EVK vs WNC.

    New in this version:
      - part number / package filter for net_inventory noise
      - power rail alias normalization before diff
      - renumbering-suspected topology classification
      - high-confidence / review-required classified diff report

    Note:
      PDF-derived netlists are approximate. This report is for engineering review, not sign-off.
    """

    TOPOLOGY_LEVELS = {
        "symbol_pin_seen",
        "connection_inferred",
        "connection_verified",
    }

    # Part number / package / package-value patterns that often slip through as label_only_nets.
    PART_NUMBER_PATTERNS = [
        # 24M_X3.2X2.5, 32.768K_X3.2X1.5
        re.compile(r"^\d+(?:\.\d+)?[KMG]?_X\d+(?:\.\d+)?X\d+(?:\.\d+)?$", re.I),
        # BQ25180YBGR_BGA8P, PIMX9352AVTXMAB_BGA306P, PCA9452AHNMP_QFN56P
        re.compile(r"^[A-Z0-9][A-Z0-9\-]{4,}_(?:BGA|FBGA|VFBGA|LFBGA|QFN|TQFN|QFP|TQFP|LQFP|DFN|WLCSP|LGA|QFN|SON|SOT)\d+P?$", re.I),
        # MTFC32GBCAQTC-IT_BGA153, MT53E1G16D1ZW-046_AAT_C style memory/device ordering codes.
        # NOTE: Do NOT include plain "MX" here. Real i.MX-related nets such as MX_POR_B
        # must not be misclassified as part numbers.
        re.compile(r"^(?:MTFC|MT53|PIMX|MIMX|PCA|PF|BQ|TPS|NX|W25|IS25|GD25)[A-Z0-9\-_.]{6,}$", re.I),
        # Passive/package values: 10UC3X6SK10, 0.47HL1.60X0.80PM3A
        re.compile(r"^\d+(?:\.\d+)?[A-Z]{1,4}\d+(?:\.\d+)?X\d+(?:\.\d+)?[A-Z0-9]*$", re.I),
        # Capacitor/resistor/inductor values with voltage/tolerance/package fragments.
        re.compile(r"^\d+(?:\.\d+)?(?:UF|NF|PF|UH|NH|MH|KR|MR|R|OHM)[A-Z0-9./_%\-]*$", re.I),
        # Explicit package names by themselves.
        re.compile(r"^(?:BGA|FBGA|VFBGA|QFN|TQFN|DFN|WLCSP|LGA|QFP|SOT)\d+P?$", re.I),
    ]

    # Default rail aliases. Keep this conservative; project-specific aliases can be passed via __init__(power_aliases=...).
    DEFAULT_POWER_ALIASES = {
        # formatting variants
        "VIN": "VIN",
        "Vin": "VIN",
        "vin": "VIN",
        "BUCK_1": "BUCK1",
        "BUCK_2": "BUCK2",
        "BUCK_3": "BUCK3",
        "BUCK_4": "BUCK4",
        "BUCK_5": "BUCK5",
        "BUCK_6": "BUCK6",
        "LDO_1": "LDO1",
        "LDO_2": "LDO2",
        "LDO_3": "LDO3",
        "LDO_4": "LDO4",
        "LDO_5": "LDO5",

        # MIMX93 EVK/WNC common rail naming variants. Adjust if your schematic uses different semantics.
        "VDD_BUCK1_0V8": "VDD_CORE_0V8",
        "VDD_BUCK2_0V6": "LPD4/x_VDDQ_0V6",
        "VDD_BUCK3_0V8": "VDD_CORE_0V8",
        "VDD_BUCK4_3V3": "VDDIO_3V3",
        "VDD_BUCK5_1V8": "VDDIO_1V8",
        "VDD_BUCK6_1V1": "LPD4/x_VDD2_1V1",
        "VDD_LDO1_1V8": "VDDIO_1V8",
        "VDD_LDO3_1V8": "VDDIO_1V8",
        "VDD_LDO4_0V8": "VDD_CORE_0V8",
        "VDD_LDO5_1V8_3V3": "VDDIO_1V8_3V3",
        "LPD4/x_VDD2": "LPD4/x_VDD2_1V1",
        "LPD4/x_VDDQ": "LPD4/x_VDDQ_0V6",
        "LPD4/X_VDD2": "LPD4/x_VDD2_1V1",
        "LPD4/X_VDDQ": "LPD4/x_VDDQ_0V6",
        "VSD_3V3": "NVCC_SD2_3V3",
        "eMMC_VDDIM": "VDD_EMMC",
    }

    POWER_LIKE_RE = re.compile(
        r"^(?:GND|AGND|DGND|PGND|VDD|VCC|VBAT|VBUS|VSYS|VIN|VOUT|VREF|NVCC|PVDD|AVDD|DVDD|BUCK|LDO|LPD4/x_VDD|LPD4/X_VDD|WIFI_\dV\d|VDDIO)",
        re.I,
    )

    # DNU/NC/RFU/RESERVED labels usually mean Do-Not-Use / No-Connect / Reserved pins.
    # They can be useful for manual review, but should not be promoted to high-confidence
    # hardware-added/removed topology differences.
    REFERENCE_ONLY_NET_RE = re.compile(
        r"^(?:DNU(?:[_\-./#].*)?|NC(?:[_\-./#].*)?|N/C(?:[_\-./#].*)?|RFU(?:[_\-./#].*)?|RESERVED(?:[_\-./#].*)?|RSVD(?:[_\-./#].*)?)$",
        re.I,
    )

    def __init__(
        self,
        *,
        clean_label_only: bool = True,
        include_deepdiff_raw: bool = True,
        max_list_items: Optional[int] = None,
        normalize_power_aliases: bool = True,
        power_aliases: Optional[Dict[str, str]] = None,
        high_confidence_threshold: float = 0.70,
        renumber_similarity_threshold: float = 0.55,
    ):
        self.clean_label_only = clean_label_only
        self.include_deepdiff_raw = include_deepdiff_raw
        self.max_list_items = max_list_items
        self.normalize_power_aliases = normalize_power_aliases
        self.power_aliases = dict(self.DEFAULT_POWER_ALIASES)
        if power_aliases:
            self.power_aliases.update(power_aliases)
        # case-insensitive alias lookup
        self._power_alias_lookup = {k.upper(): v for k, v in self.power_aliases.items()}
        self.high_confidence_threshold = high_confidence_threshold
        self.renumber_similarity_threshold = renumber_similarity_threshold

    @staticmethod
    def _as_list(value: Any) -> List[Any]:
        return value if isinstance(value, list) else []

    @staticmethod
    def _sort_unique(items: Iterable[Any]) -> List[str]:
        return sorted({str(x) for x in items if str(x).strip()})

    @staticmethod
    def _component_key(comp: dict) -> str:
        return str(comp.get("ref") or comp.get("designator") or comp.get("id") or "").strip()

    @staticmethod
    def _net_key(net: dict) -> str:
        return str(net.get("net_name") or net.get("name") or "").strip()

    @staticmethod
    def _power_key(power: Any) -> str:
        if isinstance(power, dict):
            return str(power.get("name") or power.get("net_name") or power.get("rail") or "").strip()
        if isinstance(power, str):
            return power.strip()
        return ""

    @staticmethod
    def _endpoint_key(conn: Any) -> str:
        """Normalize connection endpoint into deterministic string."""
        if isinstance(conn, dict):
            ref = str(conn.get("ref") or conn.get("component") or conn.get("designator") or "").strip()
            pin = str(conn.get("pin") or conn.get("pin_number") or "").strip()
            pin_name = str(conn.get("pin_name") or conn.get("signal") or "").strip()
            if ref and pin and pin_name:
                return f"{ref}.{pin}:{pin_name}"
            if ref and pin:
                return f"{ref}.{pin}"
            if ref and pin_name:
                return f"{ref}:{pin_name}"
            if ref:
                return ref
            return json.dumps(conn, sort_keys=True, ensure_ascii=False)
        return str(conn).strip()

    @classmethod
    def _is_part_number_or_package(cls, text: Any) -> Tuple[bool, str]:
        s = str(text or "").strip().strip("`'\" ,;:()[]{}<>")
        if not s:
            return False, ""
        # Do not reject obvious real nets before pattern checks.
        upper = s.upper()
        if upper in {"GND", "VBAT", "VBUS", "VSYS", "VIN", "VOUT"}:
            return False, ""
        # i.MX-related reset/control nets such as MX_POR_B are real schematic nets,
        # not part numbers. Keep common functional MX_* signal labels.
        if re.match(r"^MX_(?:POR|RST|RESET|INT|IRQ|EN|ON|OFF|BOOT|PMIC|WDOG|GPIO|JTAG|UART|I2C|SPI|SD|USB|ETH|CAN|CLK)", upper):
            return False, ""
        for pat in cls.PART_NUMBER_PATTERNS:
            if pat.fullmatch(s):
                return True, f"part_or_package_pattern:{pat.pattern}"
        return False, ""

    def _canonical_power_rail_name(self, name: str) -> Tuple[str, bool]:
        """Return (canonical_name, changed)."""
        if not self.normalize_power_aliases:
            return name, False
        raw = str(name or "").strip()
        if not raw:
            return raw, False
        if raw.upper() in self._power_alias_lookup:
            canon = self._power_alias_lookup[raw.upper()]
            return canon, canon != raw

        # generic formatting normalization: BUCK_4 -> BUCK4, LDO_1 -> LDO1
        canon = re.sub(r"\b(BUCK|LDO)_([0-9]+)\b", r"\1\2", raw, flags=re.I)
        # normalize common case for LPD4/X prefix
        canon = re.sub(r"^LPD4/X_", "LPD4/x_", canon, flags=re.I)
        if canon.upper() in self._power_alias_lookup:
            canon2 = self._power_alias_lookup[canon.upper()]
            return canon2, canon2 != raw
        return canon, canon != raw

    def _canonical_net_name(self, name: str) -> Tuple[str, bool]:
        """Normalize only power-like net labels. Normal signals keep exact schematic names."""
        if self.POWER_LIKE_RE.search(str(name or "")) or str(name).upper() in self._power_alias_lookup:
            return self._canonical_power_rail_name(name)
        return name, False

    def _keep_net_for_inventory(self, net_name: str, net: dict, page_title: str) -> Tuple[bool, str]:
        is_part, reason = self._is_part_number_or_package(net_name)
        if is_part:
            return False, reason
        if not self.clean_label_only:
            return True, "clean_disabled"
        keep, reason = NetLabelFilter.is_probable_net_label(
            net_name,
            source=net.get("source"),
            confidence=net.get("confidence"),
            page_title=page_title,
        )
        return keep, reason

    def _iter_page_nets(self, page: dict) -> Iterable[dict]:
        candidates: List[dict] = []
        if isinstance(page.get("label_only_nets"), list) or isinstance(page.get("connection_inferred_nets"), list):
            candidates.extend(self._as_list(page.get("label_only_nets")))
            candidates.extend(self._as_list(page.get("connection_inferred_nets")))
        else:
            candidates.extend(self._as_list(page.get("nets")))

        seen = set()
        for n in candidates:
            if not isinstance(n, dict):
                continue
            name = self._net_key(n)
            key = (name.upper(), n.get("extraction_level"), n.get("source_section"))
            if not name or key in seen:
                continue
            seen.add(key)
            yield n

    def _flatten_netlist(self, raw_json: dict) -> dict:
        global_netlist: Dict[str, Any] = {
            "components": {},
            "net_inventory": {},
            "topology": {},
            "power_rails": {},
            "page_index": {},
            "warnings": [],
            "stats": {},
            "normalization": {
                "power_aliases_applied": {},
                "filtered_net_labels": [],
                "filtered_power_rails": [],
            },
        }

        pages = raw_json.get("pages", {})
        if not isinstance(pages, dict):
            global_netlist["warnings"].append("raw_json.pages is not a dict")
            return global_netlist

        filtered_counter = Counter()
        source_counter = Counter()
        level_counter = Counter()

        def record_alias(original: str, canonical: str):
            if original == canonical:
                return
            bucket = global_netlist["normalization"]["power_aliases_applied"].setdefault(canonical, [])
            if original not in bucket:
                bucket.append(original)

        for page_key, page in pages.items():
            if not isinstance(page, dict):
                continue
            metadata = page.get("metadata", {}) if isinstance(page.get("metadata"), dict) else {}
            page_title = str(metadata.get("title") or page.get("title") or "")
            global_netlist["page_index"][page_key] = {
                "title": page_title,
                "pdf_page": metadata.get("pdf_page"),
                "kind": metadata.get("kind"),
            }

            # Components
            for comp in self._as_list(page.get("components")):
                if not isinstance(comp, dict):
                    continue
                ref = self._component_key(comp)
                if not ref:
                    continue
                item = global_netlist["components"].setdefault(ref, {
                    "ref": ref,
                    "type": comp.get("type"),
                    "value": comp.get("value"),
                    "pages": [],
                    "sources": [],
                })
                if page_key not in item["pages"]:
                    item["pages"].append(page_key)
                if comp.get("source") and comp.get("source") not in item["sources"]:
                    item["sources"].append(comp.get("source"))
                if not item.get("type") and comp.get("type"):
                    item["type"] = comp.get("type")
                if not item.get("value") and comp.get("value"):
                    item["value"] = comp.get("value")

            # Nets: inventory and topology separated
            for net in self._iter_page_nets(page):
                original_name = self._net_key(net)
                if not original_name:
                    continue
                source_counter[net.get("source") or "unknown"] += 1
                level = net.get("extraction_level") or "unknown"
                level_counter[level] += 1

                keep, reason = self._keep_net_for_inventory(original_name, net, page_title)
                if not keep:
                    if reason.startswith("part_or_package"):
                        filtered_counter["filtered_part_or_package_labels"] += 1
                    else:
                        filtered_counter["filtered_net_labels"] += 1
                    global_netlist["normalization"]["filtered_net_labels"].append({
                        "page": page_key,
                        "title": page_title,
                        "name": original_name,
                        "reason": reason,
                    })
                    continue

                name, alias_changed = self._canonical_net_name(original_name)
                if alias_changed:
                    record_alias(original_name, name)
                    filtered_counter["power_alias_normalized_net_labels"] += 1

                inv = global_netlist["net_inventory"].setdefault(name, {
                    "net_name": name,
                    "original_names": [],
                    "pages": [],
                    "sources": [],
                    "extraction_levels": [],
                })
                if original_name not in inv["original_names"]:
                    inv["original_names"].append(original_name)
                if page_key not in inv["pages"]:
                    inv["pages"].append(page_key)
                if net.get("source") and net.get("source") not in inv["sources"]:
                    inv["sources"].append(net.get("source"))
                if level and level not in inv["extraction_levels"]:
                    inv["extraction_levels"].append(level)

                conns = [self._endpoint_key(c) for c in self._as_list(net.get("connections"))]
                conns = [c for c in conns if c]
                if conns and level in self.TOPOLOGY_LEVELS:
                    topo = global_netlist["topology"].setdefault(name, {
                        "net_name": name,
                        "original_names": [],
                        "connections": [],
                        "pages": [],
                        "sources": [],
                        "confidence_min": None,
                        "confidence_max": None,
                    })
                    if original_name not in topo["original_names"]:
                        topo["original_names"].append(original_name)
                    topo["connections"] = self._sort_unique(topo["connections"] + conns)
                    if page_key not in topo["pages"]:
                        topo["pages"].append(page_key)
                    if net.get("source") and net.get("source") not in topo["sources"]:
                        topo["sources"].append(net.get("source"))
                    conf = net.get("confidence")
                    if isinstance(conf, (int, float)):
                        topo["confidence_min"] = conf if topo["confidence_min"] is None else min(topo["confidence_min"], conf)
                        topo["confidence_max"] = conf if topo["confidence_max"] is None else max(topo["confidence_max"], conf)

            # Power rails
            for power in self._as_list(page.get("power_rails")):
                original_pwr_name = self._power_key(power)
                if not original_pwr_name:
                    continue
                is_part, part_reason = self._is_part_number_or_package(original_pwr_name)
                if is_part:
                    filtered_counter["filtered_part_or_package_power_rails"] += 1
                    global_netlist["normalization"]["filtered_power_rails"].append({
                        "page": page_key,
                        "title": page_title,
                        "name": original_pwr_name,
                        "reason": part_reason,
                    })
                    continue
                if self.clean_label_only:
                    keep, reason = NetLabelFilter.is_probable_net_label(original_pwr_name, page_title=page_title)
                    if not keep:
                        filtered_counter["filtered_power_rails"] += 1
                        global_netlist["normalization"]["filtered_power_rails"].append({
                            "page": page_key,
                            "title": page_title,
                            "name": original_pwr_name,
                            "reason": reason,
                        })
                        continue

                pwr_name, alias_changed = self._canonical_power_rail_name(original_pwr_name)
                if alias_changed:
                    record_alias(original_pwr_name, pwr_name)
                    filtered_counter["power_alias_normalized_power_rails"] += 1

                item = global_netlist["power_rails"].setdefault(pwr_name, {
                    "name": pwr_name,
                    "original_names": [],
                    "voltage": None,
                    "connections": [],
                    "consumers": [],
                    "pages": [],
                    "sources": [],
                })
                if original_pwr_name not in item["original_names"]:
                    item["original_names"].append(original_pwr_name)
                if page_key not in item["pages"]:
                    item["pages"].append(page_key)
                if isinstance(power, dict):
                    if not item.get("voltage") and power.get("voltage"):
                        item["voltage"] = power.get("voltage")
                    conns = power.get("connections", []) or power.get("consumers", []) or []
                    if isinstance(conns, list):
                        endpoints = [self._endpoint_key(c) for c in conns]
                        item["connections"] = self._sort_unique(item["connections"] + endpoints)
                    consumers = power.get("consumers", [])
                    if isinstance(consumers, list):
                        item["consumers"] = self._sort_unique(item["consumers"] + [self._endpoint_key(c) for c in consumers])
                    if power.get("source") and power.get("source") not in item["sources"]:
                        item["sources"].append(power.get("source"))

        # Deterministic ordering
        for bucket in ["components", "net_inventory", "topology", "power_rails"]:
            global_netlist[bucket] = {
                k: global_netlist[bucket][k]
                for k in sorted(global_netlist[bucket].keys(), key=lambda x: x.upper())
            }
            for item in global_netlist[bucket].values():
                for list_key in ["original_names", "pages", "sources", "extraction_levels", "connections", "consumers"]:
                    if isinstance(item.get(list_key), list):
                        item[list_key] = self._sort_unique(item[list_key])

        for canon, originals in global_netlist["normalization"]["power_aliases_applied"].items():
            global_netlist["normalization"]["power_aliases_applied"][canon] = self._sort_unique(originals)

        global_netlist["stats"] = {
            "component_count": len(global_netlist["components"]),
            "net_inventory_count": len(global_netlist["net_inventory"]),
            "connected_net_count": len(global_netlist["topology"]),
            "power_rail_count": len(global_netlist["power_rails"]),
            "filtered": dict(filtered_counter),
            "power_alias_group_count": len(global_netlist["normalization"]["power_aliases_applied"]),
            "source_distribution_before_filter": dict(source_counter),
            "extraction_level_distribution_before_filter": dict(level_counter),
        }
        return global_netlist

    @staticmethod
    def _diff_key_sets(base: Dict[str, Any], custom: Dict[str, Any]) -> dict:
        b = set(base.keys())
        c = set(custom.keys())
        return {
            "added": sorted(c - b, key=str.upper),
            "removed": sorted(b - c, key=str.upper),
            "common_count": len(b & c),
            "base_count": len(b),
            "custom_count": len(c),
        }

    @staticmethod
    def _endpoint_parts(endpoint: str) -> dict:
        s = str(endpoint or "")
        # ref.pin:pin_name or ref:pin_name or ref.pin
        pin_name = ""
        left = s
        if ":" in s:
            left, pin_name = s.split(":", 1)
        ref = left
        pin = ""
        if "." in left:
            ref, pin = left.split(".", 1)
        m = re.match(r"^([A-Za-z]+)", ref or "")
        family = m.group(1).upper() if m else ""
        return {
            "raw": s,
            "ref": ref,
            "pin": pin,
            "pin_name": pin_name,
            "family": family,
        }

    @classmethod
    def _endpoint_signature(cls, endpoint: str) -> str:
        p = cls._endpoint_parts(endpoint)
        pin_name = p["pin_name"].strip().upper()
        pin = p["pin"].strip().upper()
        family = p["family"]
        # Prefer functional pin/signal name because it survives refdes renumbering.
        if pin_name and pin_name not in {"?", "NC", "N/C"}:
            return f"SIG:{pin_name}"
        # Passive/testpoint endpoints often only differ by refdes numbering.
        if family in {"R", "C", "L", "TP", "FB", "D", "Q"}:
            return f"FAM:{family}"
        if family in {"U", "J"} and pin:
            return f"{family}_PIN:{pin}"
        normalized_raw = re.sub(r"\d+", "#", str(endpoint).upper())
        return f"RAW:{normalized_raw}"

    @classmethod
    def _endpoint_family_counter(cls, endpoints: Iterable[str]) -> Counter:
        c = Counter()
        for e in endpoints:
            fam = cls._endpoint_parts(e).get("family") or "?"
            c[fam] += 1
        return c

    @staticmethod
    def _counter_overlap_ratio(a: Counter, b: Counter) -> float:
        if not a and not b:
            return 1.0
        denom = max(sum(a.values()), sum(b.values()), 1)
        inter = sum(min(a[k], b[k]) for k in set(a) | set(b))
        return inter / denom

    def _is_renumbering_suspected(self, added: List[str], removed: List[str]) -> Tuple[bool, dict]:
        if not added or not removed:
            return False, {"reason": "one_side_empty"}
        sig_added = Counter(self._endpoint_signature(e) for e in added)
        sig_removed = Counter(self._endpoint_signature(e) for e in removed)
        sig_ratio = self._counter_overlap_ratio(sig_added, sig_removed)
        fam_ratio = self._counter_overlap_ratio(self._endpoint_family_counter(added), self._endpoint_family_counter(removed))

        # Strong signal: same functional pin names or similar endpoint families.
        suspected = sig_ratio >= self.renumber_similarity_threshold or fam_ratio >= 0.70
        reason = {
            "signature_overlap_ratio": round(sig_ratio, 3),
            "family_overlap_ratio": round(fam_ratio, 3),
            "signature_added": dict(sig_added),
            "signature_removed": dict(sig_removed),
            "heuristic": "same net name with endpoint signatures/families consistent; likely refdes renumbering or extraction completeness difference",
        }
        return suspected, reason

    @staticmethod
    def _topology_confidence(item: dict) -> Optional[float]:
        vals = [item.get("confidence_min"), item.get("confidence_max")]
        vals = [v for v in vals if isinstance(v, (int, float))]
        return min(vals) if vals else None

    @classmethod
    def _is_reference_only_net_name(cls, name: Any) -> bool:
        """Return True for DNU/NC/RFU/RESERVED style labels.

        These labels are often visible pin names or no-connect markers. They are kept
        in topology/review data if extracted, but are not promoted to high-confidence
        hardware differences.
        """
        s = str(name or "").strip().strip("`'\" ,;:()[]{}<>")
        return bool(cls.REFERENCE_ONLY_NET_RE.fullmatch(s))

    def _is_high_confidence_topology_item(self, item: dict) -> bool:
        net_name = item.get("net_name") or item.get("name") or ""
        original_names = item.get("original_names", []) or []
        if self._is_reference_only_net_name(net_name) or any(self._is_reference_only_net_name(n) for n in original_names):
            return False

        conf = self._topology_confidence(item)
        if conf is None:
            # If old schema lacks confidence, do not call it high confidence.
            return False
        if conf < self.high_confidence_threshold:
            return False
        conns = item.get("connections", []) or []
        # Unknown endpoints indicate extraction uncertainty.
        if any("?" in str(c) or str(c).startswith("U?.") or str(c).startswith("U?:") for c in conns):
            return False
        return True

    def _topology_delta(self, base_topology: Dict[str, Any], custom_topology: Dict[str, Any]) -> dict:
        base_names = set(base_topology.keys())
        custom_names = set(custom_topology.keys())
        changed = {}
        renumbering_suspected = {}
        high_confidence_changed = {}
        review_required_changed = {}

        for name in sorted(base_names & custom_names, key=str.upper):
            b = set(base_topology[name].get("connections", []))
            c = set(custom_topology[name].get("connections", []))
            if b == c:
                continue
            added = sorted(c - b)
            removed = sorted(b - c)
            entry = {
                "added_connections": added,
                "removed_connections": removed,
                "base_pages": base_topology[name].get("pages", []),
                "custom_pages": custom_topology[name].get("pages", []),
                "base_confidence_min": base_topology[name].get("confidence_min"),
                "custom_confidence_min": custom_topology[name].get("confidence_min"),
            }
            changed[name] = entry
            suspected, reason = self._is_renumbering_suspected(added, removed)
            if suspected:
                renumbering_suspected[name] = {**entry, "classification_reason": reason}
            elif self._is_high_confidence_topology_item(base_topology[name]) and self._is_high_confidence_topology_item(custom_topology[name]):
                high_confidence_changed[name] = entry
            else:
                review_required_changed[name] = entry

        added_names = sorted(custom_names - base_names, key=str.upper)
        removed_names = sorted(base_names - custom_names, key=str.upper)
        high_conf_added = [n for n in added_names if self._is_high_confidence_topology_item(custom_topology[n])]
        high_conf_removed = [n for n in removed_names if self._is_high_confidence_topology_item(base_topology[n])]
        review_added = [n for n in added_names if n not in high_conf_added]
        review_removed = [n for n in removed_names if n not in high_conf_removed]
        reference_only_added = [n for n in added_names if self._is_reference_only_net_name(n)]
        reference_only_removed = [n for n in removed_names if self._is_reference_only_net_name(n)]

        return {
            "added_connected_nets": added_names,
            "removed_connected_nets": removed_names,
            "changed_connected_nets": changed,
            "changed_connected_net_count": len(changed),
            "renumbering_suspected_changed_nets": renumbering_suspected,
            "renumbering_suspected_changed_net_count": len(renumbering_suspected),
            "high_confidence_added_connected_nets": high_conf_added,
            "high_confidence_removed_connected_nets": high_conf_removed,
            "high_confidence_changed_connected_nets": high_confidence_changed,
            "reference_only_added_connected_nets": reference_only_added,
            "reference_only_removed_connected_nets": reference_only_removed,
            "reference_only_added_connected_net_count": len(reference_only_added),
            "reference_only_removed_connected_net_count": len(reference_only_removed),
            "review_required_added_connected_nets": review_added,
            "review_required_removed_connected_nets": review_removed,
            "review_required_changed_connected_nets": review_required_changed,
        }

    @staticmethod
    def _component_delta(base_components: Dict[str, Any], custom_components: Dict[str, Any]) -> dict:
        common = set(base_components) & set(custom_components)
        changed = {}
        for ref in sorted(common, key=str.upper):
            b = base_components[ref]
            c = custom_components[ref]
            diffs = {}
            for field in ["type", "value"]:
                if b.get(field) != c.get(field):
                    diffs[field] = {"base": b.get(field), "custom": c.get(field)}
            if diffs:
                changed[ref] = diffs
        return {
            **NetlistDiffer._diff_key_sets(base_components, custom_components),
            "changed_common_components": changed,
            "changed_common_component_count": len(changed),
        }

    def _classified_diff_report(self, evk_global: dict, wnc_global: dict, topology_diff: dict) -> dict:
        power_diff = self._diff_key_sets(evk_global["power_rails"], wnc_global["power_rails"])
        net_diff = self._diff_key_sets(evk_global["net_inventory"], wnc_global["net_inventory"])
        component_diff = self._diff_key_sets(evk_global["components"], wnc_global["components"])

        return {
            "high_confidence": {
                "description": "Items with connected topology and confidence >= threshold, excluding suspected refdes renumbering.",
                "threshold": self.high_confidence_threshold,
                "topology_added_connected_nets": topology_diff.get("high_confidence_added_connected_nets", []),
                "topology_removed_connected_nets": topology_diff.get("high_confidence_removed_connected_nets", []),
                "topology_changed_connected_nets": topology_diff.get("high_confidence_changed_connected_nets", {}),
                "power_rail_added": power_diff["added"],
                "power_rail_removed": power_diff["removed"],
            },
            "renumbering_suspected": {
                "description": "Same net exists on both sides but endpoint refdes/pins changed in a way that looks like renumbering or extraction-completeness difference.",
                "topology_changed_connected_nets": topology_diff.get("renumbering_suspected_changed_nets", {}),
            },
            "review_required": {
                "description": "Lower-confidence, one-sided, reference-only, or ambiguous changes that should be manually checked against schematic PDFs.",
                "topology_added_connected_nets": topology_diff.get("review_required_added_connected_nets", []),
                "topology_removed_connected_nets": topology_diff.get("review_required_removed_connected_nets", []),
                "topology_changed_connected_nets": topology_diff.get("review_required_changed_connected_nets", {}),
                "reference_only_added_connected_nets": topology_diff.get("reference_only_added_connected_nets", []),
                "reference_only_removed_connected_nets": topology_diff.get("reference_only_removed_connected_nets", []),
                "net_inventory_added": net_diff["added"],
                "net_inventory_removed": net_diff["removed"],
                "component_added": component_diff["added"],
                "component_removed": component_diff["removed"],
            },
            "normalization": {
                "baseline_power_aliases_applied": evk_global.get("normalization", {}).get("power_aliases_applied", {}),
                "custom_power_aliases_applied": wnc_global.get("normalization", {}).get("power_aliases_applied", {}),
                "baseline_filtered_net_label_count": len(evk_global.get("normalization", {}).get("filtered_net_labels", [])),
                "custom_filtered_net_label_count": len(wnc_global.get("normalization", {}).get("filtered_net_labels", [])),
                "baseline_filtered_power_rail_count": len(evk_global.get("normalization", {}).get("filtered_power_rails", [])),
                "custom_filtered_power_rail_count": len(wnc_global.get("normalization", {}).get("filtered_power_rails", [])),
            },
        }

    def _maybe_truncate(self, obj: Any) -> Any:
        if self.max_list_items is None:
            return obj
        if isinstance(obj, list) and len(obj) > self.max_list_items:
            return obj[: self.max_list_items] + [f"... truncated, total={len(obj)}"]
        if isinstance(obj, dict):
            return {k: self._maybe_truncate(v) for k, v in obj.items()}
        return obj

    def compare(self, evk_json_path: str, wnc_json_path: str, output_path: str):
        """Compare two netlists and write hw_diff_report.json."""
        print("🔍 開始合併並比對 EVK 與 WNC 的全域電路拓樸...")
        print(f"   baseline: {evk_json_path}")
        print(f"   custom  : {wnc_json_path}")

        with open(evk_json_path, "r", encoding="utf-8") as f:
            evk_raw = json.load(f)
        with open(wnc_json_path, "r", encoding="utf-8") as f:
            wnc_raw = json.load(f)

        evk_global = self._flatten_netlist(evk_raw)
        wnc_global = self._flatten_netlist(wnc_raw)

        topology_diff = self._topology_delta(evk_global["topology"], wnc_global["topology"])
        component_diff = self._component_delta(evk_global["components"], wnc_global["components"])
        net_inventory_diff = self._diff_key_sets(evk_global["net_inventory"], wnc_global["net_inventory"])
        power_rail_diff = self._diff_key_sets(evk_global["power_rails"], wnc_global["power_rails"])
        classified_diff = self._classified_diff_report(evk_global, wnc_global, topology_diff)

        diff = DeepDiff(
            {
                "components": evk_global["components"],
                "net_inventory": evk_global["net_inventory"],
                "topology": evk_global["topology"],
                "power_rails": evk_global["power_rails"],
            },
            {
                "components": wnc_global["components"],
                "net_inventory": wnc_global["net_inventory"],
                "topology": wnc_global["topology"],
                "power_rails": wnc_global["power_rails"],
            },
            ignore_order=True,
            verbose_level=2,
        )
        deepdiff_raw = json.loads(diff.to_json())

        report = {
            "metadata": {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "baseline_file": str(evk_json_path),
                "custom_file": str(wnc_json_path),
                "baseline_schema": evk_raw.get("schema") or evk_raw.get("schema_version"),
                "custom_schema": wnc_raw.get("schema") or wnc_raw.get("schema_version"),
                "clean_label_only": self.clean_label_only,
                "normalize_power_aliases": self.normalize_power_aliases,
                "high_confidence_threshold": self.high_confidence_threshold,
                "renumber_similarity_threshold": self.renumber_similarity_threshold,
                "note": "PDF-derived netlists are approximate. topology compares connected, non-label-only nets only; net_inventory compares cleaned visible labels; power rails are alias-normalized before diff.",
            },
            "summary": {
                "baseline": evk_global["stats"],
                "custom": wnc_global["stats"],
                "component_added_count": len(set(wnc_global["components"]) - set(evk_global["components"])),
                "component_removed_count": len(set(evk_global["components"]) - set(wnc_global["components"])),
                "net_inventory_added_count": len(set(wnc_global["net_inventory"]) - set(evk_global["net_inventory"])),
                "net_inventory_removed_count": len(set(evk_global["net_inventory"]) - set(wnc_global["net_inventory"])),
                "connected_net_added_count": len(set(wnc_global["topology"]) - set(evk_global["topology"])),
                "connected_net_removed_count": len(set(evk_global["topology"]) - set(wnc_global["topology"])),
                "connected_net_changed_count": topology_diff.get("changed_connected_net_count", 0),
                "renumbering_suspected_changed_net_count": topology_diff.get("renumbering_suspected_changed_net_count", 0),
                "reference_only_added_connected_net_count": topology_diff.get("reference_only_added_connected_net_count", 0),
                "reference_only_removed_connected_net_count": topology_diff.get("reference_only_removed_connected_net_count", 0),
                "high_confidence_added_connected_net_count": len(topology_diff.get("high_confidence_added_connected_nets", [])),
                "high_confidence_removed_connected_net_count": len(topology_diff.get("high_confidence_removed_connected_nets", [])),
                "high_confidence_changed_connected_net_count": len(topology_diff.get("high_confidence_changed_connected_nets", {})),
                "power_rail_added_count": len(set(wnc_global["power_rails"]) - set(evk_global["power_rails"])),
                "power_rail_removed_count": len(set(evk_global["power_rails"]) - set(wnc_global["power_rails"])),
            },
            "component_diff": component_diff,
            "net_inventory_diff": net_inventory_diff,
            "topology_diff": topology_diff,
            "power_rail_diff": power_rail_diff,
            "classified_diff": classified_diff,
            "normalization_details": {
                "baseline": evk_global.get("normalization", {}),
                "custom": wnc_global.get("normalization", {}),
            },
            "normalized_baseline_stats": evk_global["stats"],
            "normalized_custom_stats": wnc_global["stats"],
            "warnings": [
                "Do not use this PDF-derived diff for sign-off/ERC/LVS. Use CAD-native netlists for formal verification.",
                "Large added/removed counts are expected when baseline and custom PDFs use different page scopes or reference designator numbering.",
                "Label-only nets are not treated as topology unless they have explicit connections and a non-label-only extraction_level.",
                "Power rail alias normalization is heuristic; review DEFAULT_POWER_ALIASES for your project before using the result as an ECO reference.",
                "Renumbering-suspected classification is heuristic and should be manually checked on the schematic.",
                "DNU/NC/RFU/RESERVED-style labels are treated as reference-only and are not promoted to high-confidence topology differences.",
            ],
        }
        if self.include_deepdiff_raw:
            report["deepdiff_raw"] = deepdiff_raw

        report = self._maybe_truncate(report)

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

        print("✅ 比對完成！")
        print(f"   baseline stats: {evk_global['stats']}")
        print(f"   custom stats  : {wnc_global['stats']}")
        print(f"   renumbering suspected changed nets: {topology_diff.get('renumbering_suspected_changed_net_count', 0)}")
        print(f"   high-confidence topology added/removed/changed: "
              f"{len(topology_diff.get('high_confidence_added_connected_nets', []))}/"
              f"{len(topology_diff.get('high_confidence_removed_connected_nets', []))}/"
              f"{len(topology_diff.get('high_confidence_changed_connected_nets', {}))}")
        print(f"   report        : {output_path}")
        return report
