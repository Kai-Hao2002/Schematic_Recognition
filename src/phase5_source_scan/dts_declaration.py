"""Phase 5 — DTS/DTSI declaration-layer scanner (source-side, file:line provenance).

Parses ``.dts``/``.dtsi`` source into a flat list of node *declarations* — what each
file literally writes, with a ``defined_in`` locator. It deliberately does NOT resolve
``#include`` chains, apply ``&label`` overrides, or merge overlays: that is the effective
layer's job (``dts_resolution.py`` via a built ``.dtb``). Keeping the two apart is the
core Phase 5 design decision — see docs/phase5_design.md §0.

Robustness: comments (``//`` and ``/* */``) are blanked in place (offsets/line numbers
preserved), string literals are respected so braces/semicolons inside them don't confuse
the brace walker, and multi-line properties are accumulated to their terminating ``;``.
``status_literal`` is named to stress it is this file's literal value, not the effective one.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from phase3_knowledge.utils import read_text_with_fallback, relative_posix

from . import identity

_LABELS = re.compile(r"^((?:[A-Za-z_][\w-]*\s*:\s*)+)(.*)$")
_LABEL_TOKENS = re.compile(r"([A-Za-z_][\w-]*)\s*:")
_STRINGS = re.compile(r'"([^"]*)"')
_INC_CPP = re.compile(r'^\s*#\s*include\s+[<"]([^">]+)[">]')
_INC_DTS = re.compile(r'^\s*/include/\s+"([^"]+)"')


# ── comment blanking (preserves length + newlines so line numbers stay exact) ──

def _blank_comments(text: str) -> str:
    out: list[str] = []
    i, n, in_str = 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1]); i += 2; continue
            if c == '"':
                in_str = False
            i += 1; continue
        if c == '"':
            in_str = True; out.append(c); i += 1; continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                out.append(" "); i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            out.append("  "); i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                out.append("\n" if text[i] == "\n" else " "); i += 1
            if i < n:
                out.append("  "); i += 2
            continue
        out.append(c); i += 1
    return "".join(out)


_DIRECTIVE_NONNEWLINE = re.compile(r"[^\n]")


def _blank_directive_lines(text: str) -> str:
    """Blank cpp directive lines (``#include``/``#define``/``#ifdef`` …) and ``/include/``
    lines to spaces (newlines kept). They carry no terminating ``;`` and would otherwise
    leak into the brace walker's node-header buffer; includes are captured separately."""
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("#") or _INC_DTS.match(line):
            out.append(_DIRECTIVE_NONNEWLINE.sub(" ", line))
        else:
            out.append(line)
    return "".join(out)


def _scan_includes(text: str, rel: str, base_dir: Path, project_root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        for pattern, kind in ((_INC_CPP, "cpp"), (_INC_DTS, "dts")):
            m = pattern.match(line)
            if not m:
                continue
            target = m.group(1)
            resolved = (base_dir / target).resolve()
            ok = resolved.is_file()
            entries.append({"target": target, "line": line_no, "kind": kind,
                            "resolved": relative_posix(resolved, project_root) if ok else None})
            if not ok:
                unresolved.append({"kind": "missing_include", "file": rel, "target": target,
                                   "line": line_no, "reason": "include target not found relative to file dir"})
    return entries, unresolved


# ── property classification ────────────────────────────────────────────────────

def _apply_property(props: dict[str, Any], key: str, value: str | None) -> None:
    if key == "compatible" and value is not None:
        props["compatible"] = _STRINGS.findall(value)
    elif key == "reg" and value is not None:
        props["reg"] = value.strip().strip("<>").strip() or None
    elif key == "status" and value is not None:
        strings = _STRINGS.findall(value)
        props["status_literal"] = strings[0] if strings else value.strip()
    elif key in ("interrupts", "interrupts-extended"):
        props["phandle_props"]["interrupts"] = True
    elif key == "clocks":
        props["phandle_props"]["clocks"] = True
    elif key == "gpios" or key.endswith("-gpios"):
        props["phandle_props"]["gpios"].append(key)
    elif key.endswith("-supply"):
        props["phandle_props"]["supplies"].append(key)
    elif key.startswith("pinctrl-"):
        props["phandle_props"]["pinctrl"].append(key)


def _new_props() -> dict[str, Any]:
    return {
        "compatible": [],
        "reg": None,
        "status_literal": None,
        "phandle_props": {"interrupts": False, "clocks": False, "gpios": [], "supplies": [], "pinctrl": []},
    }


# ── main per-file scan ──────────────────────────────────────────────────────────

def scan_dts_file(path: Path, project_root: Path, *, role: str) -> dict[str, Any]:
    raw = read_text_with_fallback(path)
    rel = relative_posix(path, project_root)
    cleaned = _blank_directive_lines(_blank_comments(raw))
    includes, unresolved = _scan_includes(raw, rel, path.parent, project_root)

    nodes: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []

    def line_at(idx: int) -> int:
        return cleaned.count("\n", 0, idx) + 1

    def open_node(header: str, line_start: int) -> None:
        header = header.strip()
        labels: list[str] = []
        m = _LABELS.match(header)
        name = header
        if m:
            labels = _LABEL_TOKENS.findall(m.group(1))
            name = m.group(2).strip()
        if not stack:
            if name == "/":
                node_path = "/"
            elif name.startswith("&"):
                node_path = name
            else:
                node_path = "/" + name
        else:
            node_path = identity.normalize_path(stack[-1]["path"].rstrip("/") + "/" + name)
        stack.append({"name": name, "labels": labels, "path": node_path,
                      "line_start": line_start, "props": _new_props()})

    def close_node(line_end: int) -> None:
        if not stack:
            return
        frame = stack.pop()
        p = frame["props"]
        node_path = frame["path"]
        nodes.append({
            "node_id": f"{role}/{rel}#{node_path}",
            "path": node_path,
            "label": frame["labels"][0] if frame["labels"] else None,
            "labels": frame["labels"],
            "is_override": node_path.startswith("&"),
            "compatible": p["compatible"],
            "reg": p["reg"],
            "unit_address": identity.unit_address(node_path),
            "status_literal": p["status_literal"],
            "phandle_props": p["phandle_props"],
            "defined_in": {"file": rel, "line_start": frame["line_start"], "line_end": line_end},
            "role": role,
        })

    def statement(seg: str, line_no: int) -> None:
        seg = seg.strip()
        if not seg or not stack:
            return  # top-level directives (/dts-v1/, /plugin/, ...) carry no node identity
        if seg.startswith("/delete-"):
            return  # /delete-node/ , /delete-property/ — resolution-layer concern (M4)
        if "=" in seg:
            key, value = seg.split("=", 1)
            _apply_property(stack[-1]["props"], key.strip(), value.strip())
        else:
            _apply_property(stack[-1]["props"], seg, None)  # boolean property

    i, n, buf_start, in_str = 0, len(cleaned), 0, False
    while i < n:
        c = cleaned[i]
        if c == '"' and (i == 0 or cleaned[i - 1] != "\\"):
            in_str = not in_str
            i += 1; continue
        if in_str:
            i += 1; continue
        if c == "{":
            open_node(cleaned[buf_start:i], line_at(i))
            buf_start = i + 1
        elif c == "}":
            close_node(line_at(i))
            buf_start = i + 1
        elif c == ";":
            statement(cleaned[buf_start:i], line_at(buf_start))
            buf_start = i + 1
        i += 1

    nodes.sort(key=lambda nd: (nd["defined_in"]["line_start"], nd["path"]))
    if stack:
        unresolved.append({"kind": "unbalanced_braces", "file": rel,
                           "reason": f"{len(stack)} node(s) left open at EOF"})
    return {"nodes": nodes, "includes": {"file": rel, "entries": includes}, "unresolved": unresolved}


def scan_dts_tree(files: list[Path], project_root: Path, *, role: str) -> dict[str, Any]:
    all_nodes: list[dict[str, Any]] = []
    all_includes: list[dict[str, Any]] = []
    all_unresolved: list[dict[str, Any]] = []
    for path in sorted(files):
        result = scan_dts_file(path, project_root, role=role)
        all_nodes.extend(result["nodes"])
        all_includes.append(result["includes"])
        all_unresolved.extend(result["unresolved"])
    all_nodes.sort(key=lambda nd: (nd["defined_in"]["file"], nd["defined_in"]["line_start"], nd["path"]))
    return {"dts_nodes": all_nodes, "dts_includes": all_includes, "unresolved": all_unresolved}
