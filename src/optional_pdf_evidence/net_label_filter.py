import argparse
import copy
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

try:
    import fitz  # PyMuPDF, optional; only needed when --pdf is supplied
except Exception:  # pragma: no cover
    fitz = None


class NetLabelFilter:
    """
    Conservative net-label filter for PDF-derived schematics.

    Goal:
      - keep visible schematic-like net labels, power rails, buses, differential pairs
      - reject title-block words, notes, author/date fields, values, generic English words
      - reject LLM-created synthetic names such as *_NET when not visible in deterministic PDF text

    This module does NOT touch API initialization or chat.completions.create().
    """

    # Title block / drawing metadata / generic note words commonly misclassified as nets.
    STOPWORDS = {
        # title block / metadata
        "size", "model", "name", "part", "number", "sheet", "date", "rev", "revision",
        "drawn", "checked", "approved", "author", "project", "title", "document", "page",
        "hugo", "hanbin", "miracle", "december", "january", "february", "march", "april",
        "may", "june", "july", "august", "september", "october", "november",

        # common prose words / notes
        "power", "default", "output", "setting", "settings", "max", "min", "via", "register",
        "need", "address", "bit", "powered", "from", "present", "fast", "charging",
        "terminal", "only", "tested", "reserve", "reserved", "used", "cold", "reset",
        "external", "pull", "needed", "first", "time", "ramping", "are", "about",
        "strong", "voltage", "monitor", "battery", "regarding", "crystal", "for", "single",
        "ended", "bypass", "provide", "clock", "then", "pin", "has", "left", "floating",
        "node", "will", "internally", "biased", "boot", "mode", "configuration",
        "cortex", "serial", "downloader", "with", "discoverable", "parameters", "infinite",
        "loop", "test", "module", "and", "impedance", "imax", "can", "lower", "than",
        "shown", "excessive", "noise", "including", "ripple", "converter", "change",
        "have", "current", "measurement", "supply", "held", "ramp", "duration", "must",
        "not", "exceed", "data", "control", "blockid", "ground", "wifi", "lga", "pwr",
        "misc", "eth", "rf", "emmc", "pmic", "ddr", "lpddr", "can",
    }

    # Component values / table values; these are not net names.
    VALUE_PATTERNS = [
        re.compile(r"^\d+(?:\.\d+)?\s*(?:R|K|M)?R?\d*[FJ%]?$", re.I),  # 10KR1J, 0R1J, 150R1F
        re.compile(r"^\d+(?:\.\d+)?\s*(?:UF|NF|PF|UH|NH|MH|OHM|KOHM|MOHM)$", re.I),
        re.compile(r"^\d+(?:\.\d+)?V(?:/\d+(?:\.\d+)?(?:MA|A))?$", re.I),
        re.compile(r"^[23]B[01]+$", re.I),          # 2b10, 3b011
        re.compile(r"^0X[0-9A-F]+$", re.I),         # 0x25
        re.compile(r"^\d+-?BIT$", re.I),
        re.compile(r"^DNP(?:[_-]?\d.*)?$", re.I),
        re.compile(r"^DNF(?:[_-]?\d.*)?$", re.I),
    ]

    EXACT_ACCEPT = {
        # grounds / basic rails
        "GND", "AGND", "DGND", "PGND", "SGND", "GNDA", "GNDD", "GND_RF",
        "VBAT", "VBUS", "VSYS", "VIN", "VOUT", "VREF", "VDDA", "VSSA", "VINT", "SYS", "BAT",
        # common short board-level signals that otherwise look like plain words/pin names
        "SDA", "SCL", "SDAH", "SCLH", "SBU1", "SBU2", "CC1", "CC2", "DP", "DN", "D+", "D-",
        "THERM", "TS/MR", "INT", "IRQ", "RESET", "RST", "EN", "PG", "PWRON", "ONOFF",
        "SWIN", "EPAD",
    }

    POWER_PREFIXES = (
        "VDD", "VCC", "VBAT", "VBUS", "VSYS", "VIN", "VOUT", "VREF", "VDDA", "VSSA",
        "NVCC", "PVDD", "AVDD", "DVDD", "BUCK", "LDO", "SW", "SYS", "BAT", "VINT",
        "LPD4", "LPDDR", "DRAM_V", "WIFI_V", "VIO",
    )

    SIGNAL_PREFIXES = (
        "GPIO", "UART", "I2C", "I3C", "SPI", "QSPI", "FLEXSPI", "SD", "SDIO", "EMMC",
        "USB", "ETH", "ENET", "CAN", "MIPI", "CSI", "DSI", "LVDS", "JTAG", "PCM", "I2S",
        "SAI", "PDM", "PWM", "WDOG", "BOOT", "POR", "RESET", "RST", "PMIC", "RTC",
        "XTAL", "CLK", "REF", "OSC", "DRAM", "DDR", "DQ", "DQS", "DMI", "CA", "CKE",
        "CK", "CS", "ODT", "ANT", "RF", "WL", "BT", "WLAN", "COEX", "WAKE", "HOST",
        "IRQ", "INT", "ONOFF", "CTRL", "ENABLE", "EN", "AON", "MISC", "LGA",
    )

    # Suffixes often seen on real signal names.
    REAL_SIGNAL_SUFFIX_RE = re.compile(
        r"(?:_P|_N|_T|_C|_TXP|_TXN|_RXP|_RXN|_CLK|_CMD|_DATA\d+|_DQ\d+|_DQS\d+|_DM\d+|_DMI\d+|_RST|_RESET|_INT|_IRQ|_EN|_REQ|_ACK|_ON|_OFF|_SEL|_ID|_DET|_WAKE|_ACTIVE|_PRIORITY)$",
        re.I,
    )

    SYNTHETIC_SUFFIX_RE = re.compile(r"(?:_NET|_NODE|_LOAD_NET|_INTERNAL)$", re.I)

    @staticmethod
    def _clean_text(text: Any) -> str:
        s = str(text or "").strip()
        s = s.strip("`'\" ,;:()[]{}<>")
        return s

    @staticmethod
    def _compact_key(text: str) -> str:
        return re.sub(r"[^A-Za-z0-9_+/.-]+", "", text).upper()

    @classmethod
    def is_visible_exact_label(cls, name: Any, page_text: Any) -> bool:
        """Check a label against deterministic PDF text after normalization."""
        candidate = cls._compact_key(cls._clean_text(name))
        visible_text = cls._compact_key(str(page_text or ""))
        return bool(candidate and visible_text and candidate in visible_text)

    @classmethod
    def _is_value_or_number(cls, s: str) -> bool:
        if not s:
            return True
        if re.fullmatch(r"\d+", s):
            return True
        for pat in cls.VALUE_PATTERNS:
            if pat.fullmatch(s):
                return True
        return False

    @classmethod
    def is_probable_net_label(
        cls,
        text: Any,
        *,
        source: Optional[str] = None,
        confidence: Optional[float] = None,
        visible_exact_match: Optional[bool] = None,
        page_title: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Return (keep, reason)."""
        s = cls._clean_text(text)
        if len(s) < 2:
            return False, "too_short"
        if len(s) > 80:
            return False, "too_long_for_net_label"
        if any(ch.isspace() for ch in s):
            return False, "contains_whitespace"

        lower = s.lower().strip("._-/+#")
        upper = s.upper()

        if lower in cls.STOPWORDS:
            return False, "stopword_or_titleblock_word"

        if page_title:
            title_tokens = {t.lower() for t in re.findall(r"[A-Za-z0-9]+", page_title)}
            if lower in title_tokens and "_" not in s and not any(ch.isdigit() for ch in s):
                return False, "page_title_token"

        if cls._is_value_or_number(s):
            return False, "component_value_or_numeric_literal"

        # Exact short labels must be checked before rejecting mixed/lowercase words.
        if upper in cls.EXACT_ACCEPT:
            return True, "exact_known_net"

        # Reject plain English words: output, register, internal, voltage, etc.
        # Real schematic labels almost always have uppercase convention, digits, underscores, slash, or well-known exact label.
        if s.isalpha() and not s.isupper():
            return False, "plain_mixed_or_lowercase_word"

        # Reject synthetic names made by LLM when deterministic PDF text did not confirm them.
        if cls.SYNTHETIC_SUFFIX_RE.search(upper):
            if source == "llm_only_review_required" or visible_exact_match is False or (confidence is not None and confidence < 0.7):
                return False, "synthetic_llm_net_name_not_visible"

        # Allowed character set for most net labels.
        if not re.fullmatch(r"[A-Za-z0-9_+./#\-]+", s):
            return False, "invalid_characters"

        has_digit = any(ch.isdigit() for ch in s)
        has_sep = any(ch in s for ch in "_/.+-#")
        has_upper = any(ch.isupper() for ch in s)

        # Power rail names, including mixed forms such as LPD4/x_VDDQ_0V6.
        if any(upper.startswith(p) for p in cls.POWER_PREFIXES) or any(("_" + p) in upper for p in cls.POWER_PREFIXES):
            if has_digit or has_sep or upper in cls.EXACT_ACCEPT:
                return True, "power_rail_pattern"

        # Real bus/signal style names.
        if any(upper.startswith(p) for p in cls.SIGNAL_PREFIXES):
            if has_digit or has_sep or cls.REAL_SIGNAL_SUFFIX_RE.search(s):
                return True, "signal_prefix_pattern"

        # Common schematic style: all caps with '_' or digit, not a metadata word.
        if has_upper and (has_digit or "_" in s):
            # Exclude component/package/value tokens that contain no '_' and do not begin with a known signal/power prefix.
            if has_digit and "_" not in s and not any(upper.startswith(p) for p in cls.SIGNAL_PREFIXES + cls.POWER_PREFIXES):
                return False, "part_number_or_package_code"
            # Avoid keeping standalone metadata variants like 7-BIT, 3.3V/200mA already handled above.
            if cls.REAL_SIGNAL_SUFFIX_RE.search(s):
                return True, "signal_suffix_pattern"
            # Accept dense labels such as NC_K5, SD2_nRST, DQS0_c_A, LPD4/x_VDD2_1V1.
            if "_" in s and re.search(r"[A-Z]{2,}|[A-Z]+\d|\d[A-Z]", s):
                return True, "schematic_token_with_separator_or_digit"

        # Differential shorthand such as D_P / D_N is too ambiguous alone, but USB1_D_P is caught above.
        return False, "not_schematic_net_pattern"


class NetlistCleaner:
    """Clean label_only_nets / connection_inferred_nets / nets and preserve filtered-out report."""

    @staticmethod
    def _load_pdf_text_by_page(pdf_path: Optional[str]) -> Dict[str, str]:
        if not pdf_path:
            return {}
        if fitz is None:
            return {}
        doc = fitz.open(pdf_path)
        out = {}
        for i, page in enumerate(doc, start=1):
            out[f"pdf_page_{i:02d}"] = page.get_text("text").upper()
        doc.close()
        return out

    @staticmethod
    def _dedupe_nets(nets: Iterable[dict]) -> list[dict]:
        seen = set()
        out = []
        for n in nets:
            name = str(n.get("net_name") or n.get("name") or "").strip()
            key = (name.upper(), n.get("extraction_level"), n.get("source_section"))
            # For merged nets prefer one entry per net name + extraction level, regardless of crop section.
            key = (name.upper(), n.get("extraction_level"))
            if not name or key in seen:
                continue
            seen.add(key)
            out.append(n)
        return out

    @classmethod
    def clean(cls, netlist: Dict[str, Any], pdf_path: Optional[str] = None) -> Dict[str, Any]:
        cleaned = copy.deepcopy(netlist)
        page_text = cls._load_pdf_text_by_page(pdf_path)
        summary = Counter()
        filtered_all = []

        for page_key, page in cleaned.get("pages", {}).items():
            title = page.get("metadata", {}).get("title") or page.get("title") or ""
            text_upper = page_text.get(page_key, "")
            page_filtered = []

            def filter_list(items: Iterable[dict], list_name: str) -> list[dict]:
                kept = []
                for item in items or []:
                    name = item.get("net_name") or item.get("name") or ""
                    visible = None
                    if text_upper:
                        visible = NetLabelFilter._compact_key(name) in NetLabelFilter._compact_key(text_upper)
                    keep, reason = NetLabelFilter.is_probable_net_label(
                        name,
                        source=item.get("source"),
                        confidence=item.get("confidence"),
                        visible_exact_match=visible,
                        page_title=title,
                    )
                    if keep:
                        kept.append(item)
                        summary[f"kept_{list_name}"] += 1
                    else:
                        rec = {
                            "page": page_key,
                            "title": title,
                            "list": list_name,
                            "name": name,
                            "source": item.get("source"),
                            "extraction_level": item.get("extraction_level"),
                            "reason": reason,
                        }
                        page_filtered.append(rec)
                        filtered_all.append(rec)
                        summary[f"filtered_{list_name}"] += 1
                return cls._dedupe_nets(kept)

            label = filter_list(page.get("label_only_nets", []), "label_only_nets")
            conn = filter_list(page.get("connection_inferred_nets", []), "connection_inferred_nets")

            page["label_only_nets"] = label
            page["connection_inferred_nets"] = conn
            page["nets"] = cls._dedupe_nets(label + conn)
            page["filtered_out_nets"] = page_filtered

            warnings = page.setdefault("warnings", [])
            if page_filtered:
                warnings.append(f"net_label_filter_removed={len(page_filtered)} non-net labels/titleblock/note words")

        cleaned.setdefault("postprocess", {})["net_label_filter"] = {
            "enabled": True,
            "summary": dict(summary),
            "notes": [
                "Removed title-block words, prose/note tokens, component values, numeric literals, and unconfirmed synthetic LLM net names.",
                "connection_inferred_nets are preserved only when their net_name still looks like a visible schematic label.",
            ],
        }
        return cleaned

    @classmethod
    def clean_file(cls, input_json: str, output_json: str, pdf_path: Optional[str] = None, report_json: Optional[str] = None) -> Dict[str, Any]:
        data = json.loads(Path(input_json).read_text(encoding="utf-8"))
        cleaned = cls.clean(data, pdf_path=pdf_path)
        Path(output_json).write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")

        if report_json:
            items = []
            for pk, page in cleaned.get("pages", {}).items():
                items.extend(page.get("filtered_out_nets", []))
            report = {
                "summary": {
                    "filtered_out_count": len(items),
                    **cleaned.get("postprocess", {}).get("net_label_filter", {}).get("summary", {}),
                },
                "items": items,
            }
            Path(report_json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return cleaned


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean PDF-derived schematic net labels.")
    parser.add_argument("input_json", help="Input *_netlist.json")
    parser.add_argument("--output", "-o", required=True, help="Output cleaned *_netlist.json")
    parser.add_argument("--pdf", help="Optional source PDF for visible exact-match checks")
    parser.add_argument("--filtered-report", help="Optional JSON report for removed labels")
    args = parser.parse_args()

    cleaned = NetlistCleaner.clean_file(
        args.input_json,
        args.output,
        pdf_path=args.pdf,
        report_json=args.filtered_report,
    )
    summary = cleaned.get("postprocess", {}).get("net_label_filter", {}).get("summary", {})
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
