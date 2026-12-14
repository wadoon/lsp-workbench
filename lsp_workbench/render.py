"""Server-side three-column HTML report renderer with inline assets."""

from __future__ import annotations

import importlib.resources
import json
import os
import re
from functools import lru_cache
from typing import Any, Mapping
from urllib.parse import quote

from lsp_workbench.markdown import escape_html, render_markdown
from lsp_workbench.text import LineIndex, split_lines_content

try:  # pragma: no cover - import is available in the package; defensive for tests
    from lsp_workbench.plan import METHODS as _METHODS
except Exception:  # pragma: no cover
    _METHODS = ()

_SEVERITY_NAMES = {1: "error", 2: "warning", 3: "information", 4: "hint"}

_SYMBOL_KINDS = {
    1: "File",
    2: "Module",
    3: "Namespace",
    4: "Package",
    5: "Class",
    6: "Method",
    7: "Property",
    8: "Field",
    9: "Constructor",
    10: "Enum",
    11: "Interface",
    12: "Function",
    13: "Variable",
    14: "Constant",
    15: "String",
    16: "Number",
    17: "Boolean",
    18: "Array",
    19: "Object",
    20: "Key",
    21: "Null",
    22: "EnumMember",
    23: "Struct",
    24: "Event",
    25: "Operator",
    26: "TypeParameter",
}


@lru_cache(maxsize=2)
def _asset_text(name: str) -> str:
    resource = importlib.resources.files("lsp_workbench") / "assets" / name
    return resource.read_text(encoding="utf-8")


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _int_value(value: Any, default: int = 0) -> int:
    number = _int_or_none(value)
    return default if number is None else number


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _sorted_string_keys(value: Any) -> list[str]:
    mapping = _dict(value)
    return sorted(key for key in mapping if isinstance(key, str))


def _str_or_empty(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _safe_class_token(value: Any, fallback: str = "unknown") -> str:
    text = _str_or_empty(value).strip()
    if not text:
        return fallback
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "-", text)
    cleaned = cleaned.strip("-")
    return cleaned or fallback


def _severity_name(severity: Any) -> str:
    number = _int_or_none(severity)
    if number is not None and number in _SEVERITY_NAMES:
        return _SEVERITY_NAMES[number]
    if isinstance(severity, str) and severity.strip():
        return _safe_class_token(severity.lower(), "error")
    return "error"


def _severity_order(severity: Any) -> int:
    number = _int_or_none(severity)
    return number if number is not None else 9


def _utf16_width(char: str) -> int:
    return 2 if ord(char) > 0xFFFF else 1


def _utf16_col_to_index(line: str, column: int) -> int:
    if column <= 0:
        return 0
    units = 0
    for index, char in enumerate(line):
        width = _utf16_width(char)
        if units + width > column:
            return index
        units += width
    return len(line)


def _index_to_utf16_col(line: str, index: int) -> int:
    index = max(0, min(index, len(line)))
    return sum(_utf16_width(char) for char in line[:index])


def _report_href(
    target_source: Any,
    line: int,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str | None:
    if not isinstance(target_source, str) or not target_source:
        return None
    if not rendered_reports:
        return None
    target = rendered_reports.get(target_source)
    if not isinstance(target, str) or not target:
        return None
    start = os.path.dirname(output_relative or "") or "."
    relative = os.path.relpath(target, start=start).replace(os.sep, "/")
    return f"{relative}#L{max(0, line) + 1}"


def _json_for_script(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return (
        text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _normalize_state(state: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(state, Mapping):
        return {"mode": "default"}
    mode = state.get("mode")
    if mode == "all":
        return {"mode": "all"}
    if mode == "selection":
        method = state.get("method")
        action = _int_or_none(state.get("action"))
        return {
            "mode": "selection",
            "line": _int_value(state.get("line"), 0),
            "character": _int_value(state.get("character"), 0),
            "method": method if isinstance(method, str) and method else None,
            "action": action,
        }
    return {"mode": "default"}


# -- source line decoration ------------------------------------------------


def _token_classes(token: dict[str, Any]) -> str:
    type_name = token.get("type_name")
    if not isinstance(type_name, str) or not type_name:
        type_name = token.get("type", "unknown")
    classes = ["tok", "st-" + _safe_class_token(type_name)]
    modifiers = token.get("modifier_names")
    if isinstance(modifiers, list):
        for modifier in modifiers:
            safe = _safe_class_token(modifier)
            if safe != "unknown" or modifier:
                classes.append("sm-" + safe)
    return " ".join(classes)


def _probe_position(probe: dict[str, Any]) -> tuple[int, int] | None:
    position = probe.get("position")
    if isinstance(position, list) and len(position) >= 2:
        return _int_value(position[0]), _int_value(position[1])
    range_value = probe.get("range")
    if isinstance(range_value, list) and len(range_value) >= 2:
        return _int_value(range_value[0]), _int_value(range_value[1])
    return None


def _build_source_html(
    report: dict[str, Any],
    lines: list[str],
    index: LineIndex,
    state: Mapping[str, Any] | None = None,
) -> str:
    line_count = len(lines)
    bounds: list[set[int]] = [{0, len(line)} for line in lines]
    token_overlays: list[list[dict[str, Any]]] = [[] for _ in range(line_count)]
    atom_overlays: list[list[dict[str, Any]]] = [[] for _ in range(line_count)]
    diag_overlays: list[list[dict[str, Any]]] = [[] for _ in range(line_count)]
    highlight_overlays: list[list[dict[str, Any]]] = [[] for _ in range(line_count)]
    line_diags: list[tuple[int, str, str] | None] = [None] * line_count
    insertions: list[list[dict[str, Any]]] = [[] for _ in range(line_count)]
    normalized_state = _normalize_state(state)
    selected_line: int | None = None
    selected_char = 0
    if normalized_state.get("mode") == "selection":
        selected_line = _int_value(normalized_state.get("line"), 0)
        selected_char = _int_value(normalized_state.get("character"), 0)

    def add_insertion(line_no: int, pos: int, order: int, html: str) -> None:
        if 0 <= line_no < line_count:
            pos = max(0, min(pos, len(lines[line_no])))
            bounds[line_no].add(pos)
            insertions[line_no].append({"pos": pos, "order": order, "html": html})

    def add_highlight_range(
        sl: int, sc: int, el: int, ec: int, kind: str
    ) -> None:
        if sl < 0 or sl >= line_count:
            return
        last_line = min(max(el, sl), line_count - 1)
        start_label = f"{sl}:{sc}"
        end_label = f"{el}:{ec}"
        for line_no in range(sl, last_line + 1):
            line = lines[line_no]
            start_col = sc if line_no == sl else 0
            if line_no == el:
                end_col = ec
            else:
                end_col = _index_to_utf16_col(line, len(line))
            a = _utf16_col_to_index(line, start_col)
            b = _utf16_col_to_index(line, end_col)
            if b <= a:
                continue
            bounds[line_no].update((a, b))
            highlight_overlays[line_no].append(
                {
                    "a": a,
                    "b": b,
                    "kind": kind,
                    "start": start_label,
                    "end": end_label,
                }
            )

    tokens = _list(report.get("semantic_tokens"))
    for token in tokens:
        if not isinstance(token, dict):
            continue
        line_no = _int_or_none(token.get("line"))
        if line_no is None or line_no < 0 or line_no >= line_count:
            continue
        line = lines[line_no]
        start_col = max(0, _int_value(token.get("character"), 0))
        length = max(0, _int_value(token.get("length"), 0))
        end_col = start_col + length
        a = _utf16_col_to_index(line, start_col)
        b = _utf16_col_to_index(line, end_col)
        if b <= a:
            continue
        bounds[line_no].update((a, b))
        token_overlays[line_no].append(
            {"a": a, "b": b, "token": token}
        )

    for atom in _list(report.get("atoms")):
        if not isinstance(atom, dict):
            continue
        line_no = _int_or_none(atom.get("line"))
        if line_no is None or line_no < 0 or line_no >= line_count:
            continue
        end_line = _int_or_none(atom.get("end_line"))
        if end_line is not None and end_line != line_no:
            continue
        line = lines[line_no]
        start_col = max(0, _int_value(atom.get("character"), 0))
        end_col = _int_or_none(atom.get("end_character"))
        if end_col is None:
            end_col = start_col + len(_str_or_empty(atom.get("text")))
        a = _utf16_col_to_index(line, start_col)
        b = _utf16_col_to_index(line, end_col)
        if b <= a:
            continue
        bounds[line_no].update((a, b))
        atom_overlays[line_no].append({"a": a, "b": b, "atom": atom})

    for diag in _list(report.get("diagnostics")):
        if not isinstance(diag, dict):
            continue
        range_obj = _dict(diag.get("range"))
        start = _dict(range_obj.get("start"))
        end = _dict(range_obj.get("end"))
        sl = max(0, _int_value(start.get("line"), 0))
        sc = max(0, _int_value(start.get("character"), 0))
        el = max(0, _int_value(end.get("line"), sl))
        ec = max(0, _int_value(end.get("character"), sc))
        if sl >= line_count:
            continue
        last_line = min(el, line_count - 1)
        severity = _severity_name(diag.get("severity"))
        severity_rank = _severity_order(diag.get("severity"))
        message_text = _str_or_empty(diag.get("message"))
        for line_no in range(sl, last_line + 1):
            existing = line_diags[line_no]
            if existing is None or severity_rank < existing[0]:
                line_diags[line_no] = (severity_rank, severity, message_text)
            line = lines[line_no]
            if line_no == sl:
                start_col = sc
            else:
                start_col = 0
            if line_no == el:
                end_col = ec
            else:
                end_col = _index_to_utf16_col(line, len(line))
            a = 0 if line_no > sl else _utf16_col_to_index(line, start_col)
            b = len(line) if line_no < el else _utf16_col_to_index(line, end_col)
            if b <= a:
                if sl == el and line_no == sl:
                    add_insertion(
                        line_no,
                        a,
                        3,
                        '<span class="diag diag-'
                        + severity
                        + ' diag-point" data-severity="'
                        + severity
                        + '" data-line="'
                        + str(line_no)
                        + '" data-character="'
                        + str(_index_to_utf16_col(line, a))
                        + '" title="'
                        + escape_html(_str_or_empty(diag.get("message")))
                        + '"></span>',
                    )
                continue
            bounds[line_no].update((a, b))
            diag_overlays[line_no].append(
                {"a": a, "b": b, "diag": diag, "severity": severity}
            )

    if selected_line is not None:
        current_path = report.get("path")
        current_uri = report.get("uri")

        def targets_current_file(location: dict[str, Any]) -> bool:
            for key in ("workspace_path", "path"):
                value = location.get(key)
                if (
                    isinstance(value, str)
                    and value
                    and isinstance(current_path, str)
                    and value == current_path
                ):
                    return True
            uri_value = location.get("uri")
            if (
                isinstance(uri_value, str)
                and uri_value
                and isinstance(current_uri, str)
                and uri_value == current_uri
            ):
                return True
            return False

        definition_methods = {
            "textDocument/definition",
            "textDocument/declaration",
            "textDocument/typeDefinition",
            "textDocument/implementation",
        }
        for probe in _selection_probes(report, selected_line, selected_char):
            results = _dict(probe.get("results"))
            for method in _sorted_string_keys(results):
                outcome = results.get(method)
                if not isinstance(outcome, dict) or outcome.get("status") != "ok":
                    continue
                result = _dict(outcome.get("result"))
                kind = result.get("kind")
                if method == "textDocument/documentHighlight" or kind == "highlights":
                    for item in _list(result.get("highlights")):
                        if not isinstance(item, dict):
                            continue
                        sl = _int_value(item.get("start_line"), 0)
                        sc = _int_value(item.get("start_character"), 0)
                        el = _int_value(item.get("end_line"), sl)
                        ec = _int_value(item.get("end_character"), sc)
                        add_highlight_range(sl, sc, el, ec, "highlight")
                elif (
                    method in definition_methods
                    or method == "textDocument/references"
                    or kind == "locations"
                ):
                    highlight_kind = (
                        "definition" if method in definition_methods else "reference"
                    )
                    for location in _list(result.get("locations")):
                        if not isinstance(location, dict):
                            continue
                        if not targets_current_file(location):
                            continue
                        sl = _int_value(location.get("line"), 0)
                        sc = _int_value(location.get("character"), 0)
                        el = _int_value(location.get("end_line"), sl)
                        ec = _int_value(location.get("end_character"), sc)
                        add_highlight_range(sl, sc, el, ec, highlight_kind)

    document_results = _dict(report.get("document_results"))

    def ok_result(method: str) -> dict[str, Any] | None:
        outcome = document_results.get(method)
        if not isinstance(outcome, dict) or outcome.get("status") != "ok":
            return None
        result = outcome.get("result")
        return result if isinstance(result, dict) else None

    inlay_result = ok_result("textDocument/inlayHint")
    if inlay_result is not None:
        for hint in _list(inlay_result.get("hints")):
            if not isinstance(hint, dict):
                continue
            line_no = _int_or_none(hint.get("line"))
            if line_no is None or line_no < 0 or line_no >= line_count:
                continue
            line = lines[line_no]
            char = max(0, _int_value(hint.get("character"), 0))
            pos = _utf16_col_to_index(line, char)
            actual_col = _index_to_utf16_col(line, pos)
            label = escape_html(_str_or_empty(hint.get("label")))
            tooltip = hint.get("tooltip")
            title_attr = (
                ' title="' + escape_html(_str_or_empty(tooltip)) + '"'
                if isinstance(tooltip, str) and tooltip
                else ""
            )
            add_insertion(
                line_no,
                pos,
                1,
                '<span class="inlay-hint" data-pos="'
                + f"{line_no}:{actual_col}"
                + '"'
                + title_attr
                + ">"
                + label
                + "</span>",
            )

    lens_result = ok_result("textDocument/codeLens")
    if lens_result is not None:
        for lens in _list(lens_result.get("lenses")):
            if not isinstance(lens, dict):
                continue
            range_obj = _dict(lens.get("range"))
            line_no = _int_or_none(range_obj.get("start_line"))
            if line_no is None or line_no < 0 or line_no >= line_count:
                continue
            line = lines[line_no]
            char = max(0, _int_value(range_obj.get("start_character"), 0))
            pos = _utf16_col_to_index(line, char)
            actual_col = _index_to_utf16_col(line, pos)
            title = lens.get("title")
            if not isinstance(title, str) or not title:
                command = _dict(lens.get("command"))
                title = command.get("title") or "(lens)"
            add_insertion(
                line_no,
                pos,
                0,
                '<span class="code-lens" data-pos="'
                + f"{line_no}:{actual_col}"
                + '">'
                + escape_html(_str_or_empty(title))
                + "</span>",
            )

    # Collapse inline code actions per source line: deduplicate identical
    # actions across all probes on the line and group the remaining actions by
    # CodeAction.kind (like an editor's lightbulb menu).  Only one compact chip
    # per kind is rendered, all in a single non-wrapping row at the line end.
    line_action_groups: dict[
        int,
        dict[str, dict[str, Any]],
    ] = {}
    for probe in _list(report.get("probes")):
        if not isinstance(probe, dict):
            continue
        probe_id = _str_or_empty(probe.get("probe_id"))
        position = probe.get("position")
        range_value = probe.get("range")
        probe_line: int | None = None
        probe_char = 0
        if isinstance(position, list) and len(position) >= 2:
            probe_line = _int_or_none(position[0])
            probe_char = _int_value(position[1], 0)
        elif isinstance(range_value, list) and len(range_value) >= 2:
            probe_line = _int_or_none(range_value[0])
            probe_char = _int_value(range_value[1], 0)
        if probe_line is None or probe_line < 0 or probe_line >= line_count:
            continue
        line = lines[probe_line]
        pos = _utf16_col_to_index(line, max(0, probe_char))
        actual_col = _index_to_utf16_col(line, pos)
        results = _dict(probe.get("results"))
        for method in _sorted_string_keys(results):
            outcome = results.get(method)
            if not isinstance(outcome, dict) or outcome.get("status") != "ok":
                continue
            result = _dict(outcome.get("result"))
            if result.get("kind") != "code_actions":
                continue
            groups_for_line = line_action_groups.setdefault(probe_line, {})
            for action_index, action in enumerate(_list(result.get("actions"))):
                if not isinstance(action, dict):
                    continue
                kind_value = action.get("kind")
                kind = kind_value if isinstance(kind_value, str) else ""
                title = _str_or_empty(action.get("title")) or "(untitled action)"
                group = groups_for_line.setdefault(
                    kind,
                    {
                        "titles": [],
                        "seen_titles": set(),
                        "probe_id": probe_id,
                        "method": method,
                        "action_index": action_index,
                        "line": probe_line,
                        "character": actual_col,
                    },
                )
                if title not in group["seen_titles"]:
                    group["seen_titles"].add(title)
                    group["titles"].append(title)

    for line_no, groups in sorted(line_action_groups.items()):
        chips: list[str] = []
        for kind in sorted(groups, key=lambda value: (value == "", value)):
            group = groups[kind]
            titles = group["titles"]
            if len(titles) == 1:
                label = titles[0]
            elif kind:
                label = f"{kind} ({len(titles)})"
            else:
                label = f"{len(titles)} actions"
            tooltip = "; ".join(titles)
            chips.append(
                '<button type="button" class="code-action" data-action-index="'
                + str(group["action_index"])
                + '" data-probe="'
                + escape_html(group["probe_id"])
                + '" data-method="'
                + escape_html(group["method"])
                + '" data-line="'
                + str(group["line"])
                + '" data-character="'
                + str(group["character"])
                + '" title="'
                + escape_html(tooltip)
                + '">'
                + escape_html(label)
                + "</button>"
            )
        add_insertion(
            line_no,
            len(lines[line_no]),
            2,
            '<span class="code-actions-inline" aria-label="Code actions">'
            + "".join(chips)
            + "</span>",
        )

    def picking_overlay(
        overlays: list[dict[str, Any]], a: int, b: int
    ) -> dict[str, Any] | None:
        for overlay in overlays:
            if overlay["a"] <= a and b <= overlay["b"]:
                return overlay
        return None

    rendered_lines: list[str] = []
    for line_no, line in enumerate(lines):
        line_bounds = sorted(bounds[line_no])
        line_insertions = sorted(
            insertions[line_no],
            key=lambda item: (item["pos"], item["order"], item["html"]),
        )
        insertion_cursor = 0
        parts: list[str] = []
        line_diag = line_diags[line_no]
        if line_diag is not None:
            _rank, severity, message = line_diag
            parts.append(
                '<span class="gutter-marker diag-'
                + severity
                + '" data-severity="'
                + severity
                + '" title="'
                + escape_html(message)
                + '"></span>'
            )
        selection_index = (
            _utf16_col_to_index(line, selected_char)
            if selected_line == line_no
            else None
        )

        def emit_insertions(pos: int) -> None:
            nonlocal insertion_cursor
            while (
                insertion_cursor < len(line_insertions)
                and line_insertions[insertion_cursor]["pos"] <= pos
            ):
                parts.append(line_insertions[insertion_cursor]["html"])
                insertion_cursor += 1

        for boundary_index, pos in enumerate(line_bounds):
            emit_insertions(pos)
            if boundary_index + 1 >= len(line_bounds):
                continue
            next_pos = line_bounds[boundary_index + 1]
            if next_pos <= pos:
                continue
            a, b = pos, next_pos
            chunk = escape_html(line[a:b])
            token_overlay = picking_overlay(token_overlays[line_no], a, b)
            atom_overlay = (
                None
                if token_overlay is not None
                else picking_overlay(atom_overlays[line_no], a, b)
            )
            utf16_start = _index_to_utf16_col(line, a)
            utf16_end = _index_to_utf16_col(line, b)
            offset = index.line_offset(line_no) + a
            selected_match = (
                selection_index is not None
                and (
                    a <= selection_index < b
                    or (selection_index == len(line) and b == len(line))
                )
            )
            if token_overlay is not None:
                token = token_overlay["token"]
                token_classes = _token_classes(token)
                if selected_match:
                    token_classes += " is-selected"
                chunk = (
                    '<span class="'
                    + token_classes
                    + '" data-pos="'
                    + f"{line_no}:{utf16_start}"
                    + '" data-end-pos="'
                    + f"{line_no}:{utf16_end}"
                    + '" data-offset="'
                    + str(offset)
                    + '">'
                    + chunk
                    + "</span>"
                )
            elif atom_overlay is not None:
                atom = atom_overlay["atom"]
                atom_classes = "tok atom"
                if selected_match:
                    atom_classes += " is-selected"
                chunk = (
                    '<span class="'
                    + atom_classes
                    + '" data-pos="'
                    + f"{line_no}:{utf16_start}"
                    + '" data-end-pos="'
                    + f"{line_no}:{utf16_end}"
                    + '" data-offset="'
                    + str(offset)
                    + '" data-atom-index="'
                    + str(_int_value(atom.get("index"), 0))
                    + '">'
                    + chunk
                    + "</span>"
                )
            active_diags = [
                overlay
                for overlay in diag_overlays[line_no]
                if overlay["a"] <= a and b <= overlay["b"]
            ]
            active_diags.sort(
                key=lambda overlay: (
                    _severity_order(overlay["diag"].get("severity")),
                    overlay["a"],
                    overlay["b"],
                    _str_or_empty(overlay["diag"].get("message")),
                )
            )
            for overlay in active_diags:
                diag = overlay["diag"]
                severity = overlay["severity"]
                message = _str_or_empty(diag.get("message"))
                chunk = (
                    '<span class="diag diag-'
                    + severity
                    + '" data-severity="'
                    + severity
                    + '" data-line="'
                    + str(line_no)
                    + '" data-character="'
                    + str(utf16_start)
                    + '" title="'
                    + escape_html(message)
                    + '">'
                    + chunk
                    + "</span>"
                )
            active_highlights = [
                overlay
                for overlay in highlight_overlays[line_no]
                if overlay["a"] <= a and b <= overlay["b"]
            ]
            if active_highlights:
                kinds = sorted(
                    {str(overlay["kind"]) for overlay in active_highlights}
                )
                first = active_highlights[0]
                chunk = (
                    '<span class="'
                    + " ".join(["hl", "hl-active"] + ["hl-" + kind for kind in kinds])
                    + '" data-hl-start="'
                    + escape_html(_str_or_empty(first.get("start")))
                    + '" data-hl-end="'
                    + escape_html(_str_or_empty(first.get("end")))
                    + '" data-hl-kind="'
                    + escape_html(",".join(kinds))
                    + '">'
                    + chunk
                    + "</span>"
                )
            parts.append(chunk)
        emit_insertions(len(line))
        rendered_lines.append(
            f'<div class="line" data-line="{line_no}">{"".join(parts)}</div>'
        )
    return "\n".join(rendered_lines)


# -- shared result rendering ----------------------------------------------


def _render_json_block(value: Any) -> str:
    try:
        text = json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        text = repr(value)
    return "<pre>" + escape_html(text) + "</pre>"


def _render_snippet(snippet: Any) -> str:
    if isinstance(snippet, str):
        return '<pre class="snippet">' + escape_html(snippet) + "</pre>"
    return '<span class="muted">snippet unavailable</span>'


def _render_location(
    location: Any,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    loc = _dict(location)
    workspace_path = loc.get("workspace_path")
    raw_path = loc.get("path")
    uri = loc.get("uri")
    display_path = (
        workspace_path
        if isinstance(workspace_path, str) and workspace_path
        else raw_path
        if isinstance(raw_path, str) and raw_path
        else uri
        if isinstance(uri, str) and uri
        else "(unknown)"
    )
    line = _int_value(loc.get("line"), 0)
    character = _int_value(loc.get("character"), 0)
    target_source = (
        workspace_path
        if isinstance(workspace_path, str) and workspace_path
        else raw_path
        if isinstance(raw_path, str) and raw_path
        else None
    )
    href = _report_href(target_source, line, rendered_reports, output_relative)
    label = f"{display_path}:{line + 1}:{character + 1}"
    if href is not None:
        header = (
            '<a class="loc-link" href="'
            + escape_html(href)
            + '">'
            + escape_html(label)
            + "</a>"
        )
    else:
        header = '<span class="loc-path">' + escape_html(label) + "</span>"
    extras = ""
    if loc.get("in_workspace") is False:
        extras = ' <span class="badge">outside workspace</span>'
    snippet = _render_snippet(loc.get("snippet"))
    return '<div class="loc">' + header + extras + snippet + "</div>"


def _render_locations(
    locations: Any,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    items = [item for item in _list(locations) if isinstance(item, dict)]
    if not items:
        return '<p class="muted">No locations.</p>'
    return '<div class="locations">' + "".join(
        _render_location(item, rendered_reports, output_relative) for item in items
    ) + "</div>"


def _render_edit_previews(
    previews: Any,
    rendered_reports: Mapping[str, str] | None = None,
    output_relative: str | None = None,
) -> str:
    items = [item for item in _list(previews) if isinstance(item, dict)]
    if not items:
        return ""
    parts: list[str] = []
    for preview in items:
        workspace_path = preview.get("workspace_path")
        raw_path = preview.get("path")
        uri = preview.get("uri")
        display_path = (
            workspace_path
            if isinstance(workspace_path, str) and workspace_path
            else raw_path
            if isinstance(raw_path, str) and raw_path
            else uri
            if isinstance(uri, str) and uri
            else "(unknown)"
        )
        kind = _str_or_empty(preview.get("kind"))
        sl = _int_value(preview.get("start_line"), 0)
        sc = _int_value(preview.get("start_character"), 0)
        el = _int_value(preview.get("end_line"), 0)
        ec = _int_value(preview.get("end_character"), 0)
        old_text = preview.get("old_text")
        old_display = old_text if isinstance(old_text, str) else "(not available)"
        new_text = preview.get("new_text")
        new_display = new_text if isinstance(new_text, str) else ""
        parts.append(
            '<div class="edit-preview" data-kind="'
            + escape_html(kind)
            + '">'
            + '<div class="edit-meta">'
            + escape_html(f"{display_path}:{sl + 1}:{sc + 1} - {el + 1}:{ec + 1} ({kind or 'edit'})")
            + "</div>"
            + '<div class="edit-old-label">old</div>'
            + '<pre class="edit-old">'
            + escape_html(old_display)
            + "</pre>"
            + '<div class="edit-new-label">new</div>'
            + '<pre class="edit-new">'
            + escape_html(new_display)
            + "</pre>"
            + "</div>"
        )
    return "".join(parts)


def _render_command(command: Any) -> str:
    cmd = _dict(command)
    if not cmd:
        return ""
    parts = ['<div class="command">']
    title = _str_or_empty(cmd.get("title"))
    name = _str_or_empty(cmd.get("command"))
    if title:
        parts.append("<strong>" + escape_html(title) + "</strong> ")
    if name:
        parts.append("<code>" + escape_html(name) + "</code>")
    arguments = cmd.get("arguments")
    if arguments:
        parts.append(_render_json_block(arguments))
    parts.append("</div>")
    return "".join(parts)


def _render_action(
    action: Any,
    index: int,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    item = _dict(action)
    parts = [
        '<li class="action" data-action-index="'
        + str(index)
        + '">'
        + '<span class="action-title">'
        + escape_html(_str_or_empty(item.get("title")) or "(untitled action)")
        + "</span>"
    ]
    kind = item.get("kind")
    if isinstance(kind, str) and kind:
        parts.append(' <span class="badge">' + escape_html(kind) + "</span>")
    if item.get("preferred"):
        parts.append(' <span class="badge">preferred</span>')
    disabled = _dict(item.get("disabled"))
    if disabled.get("reason"):
        parts.append(
            ' <span class="muted">disabled: '
            + escape_html(_str_or_empty(disabled.get("reason")))
            + "</span>"
        )
    edit_html = _render_edit_previews(
        item.get("edit_preview"), rendered_reports, output_relative
    )
    if edit_html:
        parts.append(edit_html)
    command_html = _render_command(item.get("command"))
    if command_html:
        parts.append(command_html)
    diagnostics = _list(item.get("diagnostics"))
    if diagnostics:
        parts.append(
            ' <span class="muted">'
            + str(len(diagnostics))
            + " diagnostic(s)</span>"
        )
    parts.append("</li>")
    return "".join(parts)


def _render_actions(
    actions: Any,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    items = _list(actions)
    if not items:
        return '<p class="muted">No code actions.</p>'
    return '<ol class="actions action-list">' + "".join(
        _render_action(action, index, rendered_reports, output_relative)
        for index, action in enumerate(items)
    ) + "</ol>"


def _render_symbol_items(
    symbols: Any,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    items = [item for item in _list(symbols) if isinstance(item, dict)]
    if not items:
        return ""
    parts: list[str] = ['<ul class="symbols-tree">']
    for symbol in items:
        name = _str_or_empty(symbol.get("name")) or "(symbol)"
        selection = _dict(symbol.get("selection_range"))
        line = _int_or_none(selection.get("start_line"))
        character = _int_or_none(selection.get("start_character"))
        if line is None:
            line = _int_or_none(symbol.get("line"))
            character = _int_or_none(symbol.get("character"))
        if line is None:
            range_obj = _dict(symbol.get("range"))
            line = _int_or_none(range_obj.get("start_line"))
            character = _int_or_none(range_obj.get("start_character"))
        line = 0 if line is None else line
        character = 0 if character is None else character
        symbol_workspace_path = symbol.get("workspace_path")
        symbol_path = symbol.get("path")
        symbol_target = (
            symbol_workspace_path
            if isinstance(symbol_workspace_path, str) and symbol_workspace_path
            else symbol_path
            if isinstance(symbol_path, str) and symbol_path
            else None
        )
        href = _report_href(
            symbol_target,
            line,
            rendered_reports,
            output_relative,
        )
        link_href = href if href is not None else f"#pos={line}:{character}"
        parts.append("<li>")
        kind = _int_or_none(symbol.get("kind"))
        kind_label = _SYMBOL_KINDS.get(kind, "Symbol") if kind is not None else "Symbol"
        parts.append('<span class="symbol-kind">' + escape_html(kind_label) + "</span> ")
        parts.append(
            '<a class="symbol-link" href="'
            + escape_html(link_href)
            + '" data-pos="'
            + f"{line}:{character}"
            + '">'
            + escape_html(name)
            + "</a>"
        )
        detail = symbol.get("detail")
        if isinstance(detail, str) and detail:
            parts.append(' <span class="muted">' + escape_html(detail) + "</span>")
        parts.append(
            ' <span class="muted">'
            + escape_html(f"{line + 1}:{character + 1}")
            + "</span>"
        )
        children = _render_symbol_items(
            symbol.get("children"), rendered_reports, output_relative
        )
        if children:
            parts.append(children)
        parts.append("</li>")
    parts.append("</ul>")
    return "".join(parts)


def _render_hover(result: dict[str, Any]) -> str:
    markdown = result.get("markdown")
    plaintext = result.get("plaintext")
    parts: list[str] = ['<div class="hover-markdown">']
    if isinstance(markdown, str) and markdown:
        parts.append(render_markdown(markdown))
    if isinstance(plaintext, str) and plaintext:
        parts.append("<pre>" + escape_html(plaintext) + "</pre>")
    if len(parts) == 1:
        parts.append('<span class="muted">(empty hover)</span>')
    parts.append("</div>")
    return "".join(parts)


def _render_completion(result: dict[str, Any]) -> str:
    items = [item for item in _list(result.get("items")) if isinstance(item, dict)]
    if not items:
        return '<p class="muted">No completion items.</p>'
    parts: list[str] = ['<ul class="details-list completion-list">']
    for item in items[:500]:
        parts.append("<li>")
        parts.append(
            "<code>"
            + escape_html(_str_or_empty(item.get("label")))
            + "</code>"
        )
        if item.get("kind") is not None:
            parts.append(
                ' <span class="muted">kind '
                + escape_html(str(item.get("kind")))
                + "</span>"
            )
        if item.get("detail"):
            parts.append(" — " + escape_html(_str_or_empty(item.get("detail"))))
        if item.get("deprecated"):
            parts.append(' <span class="badge">deprecated</span>')
        if item.get("documentation"):
            parts.append("<pre>" + escape_html(_str_or_empty(item.get("documentation"))) + "</pre>")
        if item.get("insert_text"):
            parts.append(
                '<pre class="insert-text">'
                + escape_html(_str_or_empty(item.get("insert_text")))
                + "</pre>"
            )
        edit = item.get("text_edit")
        if isinstance(edit, dict):
            parts.append(_render_edit_previews([edit]))
        additional = item.get("additional_text_edits")
        if additional:
            parts.append(_render_edit_previews(additional))
        command_html = _render_command(item.get("command"))
        if command_html:
            parts.append(command_html)
        parts.append("</li>")
    parts.append("</ul>")
    if len(items) > 500:
        parts.append(
            '<p class="muted">Showing first 500 of '
            + str(len(items))
            + " items.</p>"
        )
    return "".join(parts)


def _render_signature_help(result: dict[str, Any]) -> str:
    signatures = [
        item for item in _list(result.get("signatures")) if isinstance(item, dict)
    ]
    if not signatures:
        return '<p class="muted">No signatures.</p>'
    active_signature = _int_or_none(result.get("active_signature"))
    parts: list[str] = ['<ul class="details-list signature-list">']
    for sig_index, signature in enumerate(signatures):
        marker = " (active)" if active_signature == sig_index else ""
        parts.append("<li>")
        parts.append(
            "<code>"
            + escape_html(_str_or_empty(signature.get("label")))
            + "</code>"
            + escape_html(marker)
        )
        if signature.get("documentation"):
            parts.append(
                "<pre>"
                + escape_html(_str_or_empty(signature.get("documentation")))
                + "</pre>"
            )
        parameters = [
            param
            for param in _list(signature.get("parameters"))
            if isinstance(param, dict)
        ]
        if parameters:
            parts.append('<ul class="details-list">')
            for param in parameters:
                label = param.get("label")
                if isinstance(label, list):
                    label_text = " ".join(str(part) for part in label)
                else:
                    label_text = _str_or_empty(label)
                parts.append("<li><code>" + escape_html(label_text) + "</code>")
                if param.get("documentation"):
                    parts.append(
                        " — "
                        + escape_html(_str_or_empty(param.get("documentation")))
                    )
                parts.append("</li>")
            parts.append("</ul>")
        parts.append("</li>")
    parts.append("</ul>")
    return "".join(parts)


def _render_document_symbols(result: dict[str, Any]) -> str:
    tree = _render_symbol_items(result.get("symbols"), None, None)
    return tree or '<p class="muted">No document symbols.</p>'


def _render_workspace_symbols(
    result: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    symbols = [item for item in _list(result.get("symbols")) if isinstance(item, dict)]
    if not symbols:
        return '<p class="muted">No workspace symbols.</p>'
    parts: list[str] = ['<ul class="details-list">']
    for symbol in symbols:
        parts.append("<li>")
        name = _str_or_empty(symbol.get("name"))
        kind = _int_or_none(symbol.get("kind"))
        if kind is not None:
            parts.append(
                '<span class="symbol-kind">'
                + escape_html(_SYMBOL_KINDS.get(kind, "Symbol"))
                + "</span> "
            )
        parts.append("<strong>" + escape_html(name) + "</strong>")
        container = symbol.get("container_name")
        if isinstance(container, str) and container:
            parts.append(" — " + escape_html(container))
        location = symbol.get("location")
        if isinstance(location, dict):
            parts.append(_render_location(location, rendered_reports, output_relative))
        elif isinstance(symbol.get("workspace_path"), str) or isinstance(
            symbol.get("path"), str
        ):
            parts.append(_render_location(symbol, rendered_reports, output_relative))
        parts.append("</li>")
    parts.append("</ul>")
    return "".join(parts)


def _render_highlights(result: dict[str, Any]) -> str:
    items = [item for item in _list(result.get("highlights")) if isinstance(item, dict)]
    if not items:
        return '<p class="muted">No highlights.</p>'
    parts: list[str] = ['<ul class="details-list">']
    for item in items:
        sl = _int_value(item.get("start_line"), 0)
        sc = _int_value(item.get("start_character"), 0)
        el = _int_value(item.get("end_line"), sl)
        ec = _int_value(item.get("end_character"), sc)
        parts.append(
            '<li><a href="#pos='
            + f"{sl}:{sc}"
            + '" data-pos="'
            + f"{sl}:{sc}"
            + '">'
            + escape_html(f"{sl + 1}:{sc + 1} - {el + 1}:{ec + 1}")
            + "</a>"
            + (
                ' <span class="badge">kind '
                + escape_html(str(item.get("kind")))
                + "</span>"
                if item.get("kind") is not None
                else ""
            )
            + "</li>"
        )
    parts.append("</ul>")
    return "".join(parts)


def _render_document_links(
    result: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    links = [item for item in _list(result.get("links")) if isinstance(item, dict)]
    if not links:
        return '<p class="muted">No document links.</p>'
    parts: list[str] = ['<ul class="details-list links-list">']
    for link in links:
        range_obj = _dict(link.get("range"))
        line = _int_value(range_obj.get("start_line"), 0)
        character = _int_value(range_obj.get("start_character"), 0)
        workspace_path = link.get("workspace_path")
        raw_path = link.get("path")
        target = link.get("target")
        display_path = (
            workspace_path
            if isinstance(workspace_path, str) and workspace_path
            else raw_path
            if isinstance(raw_path, str) and raw_path
            else target
            if isinstance(target, str) and target
            else "(link)"
        )
        link_target = (
            workspace_path
            if isinstance(workspace_path, str) and workspace_path
            else raw_path
            if isinstance(raw_path, str) and raw_path
            else None
        )
        href = _report_href(
            link_target,
            line,
            rendered_reports,
            output_relative,
        )
        parts.append(
            '<li class="document-link-item"><span class="muted">'
            + escape_html(f"{line + 1}:{character + 1}")
            + "</span> "
        )
        if href is not None:
            parts.append(
                '<a class="loc-link" href="'
                + escape_html(href)
                + '">'
                + escape_html(display_path)
                + "</a>"
            )
        else:
            parts.append(
                '<span class="loc-path">' + escape_html(display_path) + "</span>"
            )
        if link.get("tooltip"):
            parts.append(" — " + escape_html(_str_or_empty(link.get("tooltip"))))
        parts.append("</li>")
    parts.append("</ul>")
    return "".join(parts)


def _render_colors(result: dict[str, Any]) -> str:
    colors = [item for item in _list(result.get("colors")) if isinstance(item, dict)]
    if not colors:
        return '<p class="muted">No document colors.</p>'
    parts: list[str] = ['<ul class="details-list colors-list">']
    for color in colors:
        red = color.get("red", 0.0)
        green = color.get("green", 0.0)
        blue = color.get("blue", 0.0)
        alpha = color.get("alpha", 1.0)

        def channel(value: Any) -> int:
            try:
                number = float(value)
                if number != number or number in (float("inf"), float("-inf")):
                    return 0
                return max(0, min(255, int(round(number * 255))))
            except (TypeError, ValueError, OverflowError):
                return 0

        def alpha_value(value: Any) -> float:
            try:
                number = float(value)
                if number != number or number in (float("inf"), float("-inf")):
                    return 1.0
                return max(0.0, min(1.0, number))
            except (TypeError, ValueError, OverflowError):
                return 1.0

        rgba = (
            f"rgba({channel(red)}, {channel(green)}, {channel(blue)}, "
            f"{alpha_value(alpha):.2f})"
        )
        sl = _int_value(color.get("start_line"), 0)
        sc = _int_value(color.get("start_character"), 0)
        parts.append(
            '<li><span class="color-swatch" style="background: '
            + escape_html(rgba)
            + '"></span>'
            + escape_html(rgba)
            + ' <span class="muted">'
            + escape_html(f"{sl + 1}:{sc + 1}")
            + "</span></li>"
        )
    parts.append("</ul>")
    return "".join(parts)


def _render_folding_ranges(result: dict[str, Any]) -> str:
    ranges = [item for item in _list(result.get("ranges")) if isinstance(item, dict)]
    if not ranges:
        return '<p class="muted">No folding ranges.</p>'
    parts: list[str] = ['<ul class="details-list folding-list">']
    for item in ranges:
        start_line = _int_value(item.get("start_line"), 0)
        end_line = _int_value(item.get("end_line"), 0)
        kind = item.get("kind")
        parts.append(
            "<li>"
            + escape_html(f"lines {start_line + 1}–{end_line + 1}")
            + (
                ' <span class="badge">' + escape_html(_str_or_empty(kind)) + "</span>"
                if isinstance(kind, str) and kind
                else ""
            )
            + "</li>"
        )
    parts.append("</ul>")
    return "".join(parts)


def _render_code_lenses(result: dict[str, Any]) -> str:
    lenses = [item for item in _list(result.get("lenses")) if isinstance(item, dict)]
    if not lenses:
        return '<p class="muted">No code lenses.</p>'
    parts: list[str] = ['<ul class="details-list lenses-list">']
    for lens in lenses:
        range_obj = _dict(lens.get("range"))
        line = _int_value(range_obj.get("start_line"), 0)
        character = _int_value(range_obj.get("start_character"), 0)
        title = lens.get("title")
        if not isinstance(title, str) or not title:
            title = _dict(lens.get("command")).get("title") or "(lens)"
        parts.append(
            '<li><span class="code-lens" data-pos="'
            + f"{line}:{character}"
            + '">'
            + escape_html(title)
            + "</span>"
            + _render_command(lens.get("command"))
            + "</li>"
        )
    parts.append("</ul>")
    return "".join(parts)


def _render_inlay_hints(result: dict[str, Any]) -> str:
    hints = [item for item in _list(result.get("hints")) if isinstance(item, dict)]
    if not hints:
        return '<p class="muted">No inlay hints.</p>'
    parts: list[str] = ['<ul class="details-list hints-list">']
    for hint in hints:
        line = _int_value(hint.get("line"), 0)
        character = _int_value(hint.get("character"), 0)
        parts.append(
            '<li><span class="inlay-hint" data-pos="'
            + f"{line}:{character}"
            + '">'
            + escape_html(_str_or_empty(hint.get("label")))
            + "</span>"
            + f' <span class="muted">{line + 1}:{character + 1}</span>'
        )
        tooltip = hint.get("tooltip")
        if isinstance(tooltip, str) and tooltip:
            parts.append(" — " + escape_html(tooltip))
        parts.append("</li>")
    parts.append("</ul>")
    return "".join(parts)


def _render_diagnostics_list(diagnostics: Any) -> str:
    items = [item for item in _list(diagnostics) if isinstance(item, dict)]
    if not items:
        return '<p class="muted">No diagnostics.</p>'
    parts: list[str] = ['<ul class="details-list diagnostics-list">']
    for diag in items:
        range_obj = _dict(diag.get("range"))
        start = _dict(range_obj.get("start"))
        end = _dict(range_obj.get("end"))
        sl = _int_value(start.get("line"), 0)
        sc = _int_value(start.get("character"), 0)
        severity = _severity_name(diag.get("severity"))
        parts.append(
            '<li class="diag-item">'
            + '<span class="badge diag-'
            + severity
            + '">'
            + escape_html(severity)
            + "</span> "
            + escape_html(_str_or_empty(diag.get("message")))
        )
        code = diag.get("code")
        if code is not None:
            parts.append(" <code>" + escape_html(str(code)) + "</code>")
        source = diag.get("source")
        if isinstance(source, str) and source:
            parts.append(" <span class=\"muted\">(" + escape_html(source) + ")</span>")
        parts.append(
            ' <span class="muted">'
            + escape_html(
                f"{sl + 1}:{sc + 1}-{_int_value(end.get('line'), sl) + 1}:{_int_value(end.get('character'), sc) + 1}"
            )
            + "</span></li>"
        )
    parts.append("</ul>")
    return "".join(parts)


def _render_selection_ranges(result: dict[str, Any]) -> str:
    ranges = [item for item in _list(result.get("ranges")) if isinstance(item, dict)]
    if not ranges:
        return '<p class="muted">No selection ranges.</p>'
    parts: list[str] = ['<ul class="details-list">']
    for item in ranges:
        parts.append('<li><span class="muted">range</span>')
        node: dict[str, Any] | None = item
        depth = 0
        while isinstance(node, dict) and depth < 20:
            sl = _int_value(node.get("start_line"), 0)
            sc = _int_value(node.get("start_character"), 0)
            el = _int_value(node.get("end_line"), sl)
            ec = _int_value(node.get("end_character"), sc)
            parts.append(
                "<div>"
                + escape_html(f"{sl + 1}:{sc + 1} - {el + 1}:{ec + 1}")
                + "</div>"
            )
            parent = node.get("parent")
            node = parent if isinstance(parent, dict) else None
            depth += 1
        parts.append("</li>")
    parts.append("</ul>")
    return "".join(parts)


def _render_semantic_tokens(result: dict[str, Any]) -> str:
    tokens = [item for item in _list(result.get("tokens")) if isinstance(item, dict)]
    if not tokens:
        return '<p class="muted">No semantic tokens.</p>'
    parts: list[str] = ['<ul class="details-list token-list">']
    for token in tokens[:500]:
        line = _int_value(token.get("line"), 0)
        character = _int_value(token.get("character"), 0)
        length = _int_value(token.get("length"), 0)
        type_name = _str_or_empty(token.get("type_name") or token.get("type"))
        modifiers = token.get("modifier_names")
        modifier_text = (
            " " + " ".join(_str_or_empty(m) for m in modifiers)
            if isinstance(modifiers, list) and modifiers
            else ""
        )
        parts.append(
            "<li>"
            + escape_html(f"{line + 1}:{character + 1} len {length}")
            + ' <span class="tok st-'
            + _safe_class_token(type_name)
            + '">'
            + escape_html(type_name)
            + "</span>"
            + escape_html(modifier_text)
            + "</li>"
        )
    parts.append("</ul>")
    if len(tokens) > 500:
        parts.append(
            '<p class="muted">Showing first 500 of '
            + str(len(tokens))
            + " tokens.</p>"
        )
    return "".join(parts)


def _render_resolve_item(
    kind: str,
    result: dict[str, Any],
    rendered_reports: Mapping[str, str] | None = None,
    output_relative: str | None = None,
) -> str:
    key = {"code_lens": "lens", "inlay_hint": "hint", "document_link": "link"}.get(
        kind, kind
    )
    item = result.get(key)
    if not isinstance(item, dict):
        return '<p class="muted">(empty resolve result)</p>'
    parts = ['<div class="resolved-item" data-kind="' + escape_html(kind) + '">']
    if kind == "code_lens":
        range_obj = _dict(item.get("range"))
        line = _int_value(range_obj.get("start_line"), 0)
        character = _int_value(range_obj.get("start_character"), 0)
        title = item.get("title")
        if not isinstance(title, str) or not title:
            title = _dict(item.get("command")).get("title") or "(lens)"
        parts.append(
            '<div class="resolved-summary">code lens: <strong>'
            + escape_html(title)
            + '</strong> <span class="muted">'
            + escape_html(f"{line + 1}:{character + 1}")
            + "</span></div>"
        )
        command_html = _render_command(item.get("command"))
        if command_html:
            parts.append(command_html)
    elif kind == "inlay_hint":
        line = _int_value(item.get("line"), 0)
        character = _int_value(item.get("character"), 0)
        parts.append(
            '<div class="resolved-summary">inlay hint: <span class="inlay-hint">'
            + escape_html(_str_or_empty(item.get("label")))
            + '</span> <span class="muted">'
            + escape_html(f"{line + 1}:{character + 1}")
            + "</span></div>"
        )
        tooltip = item.get("tooltip")
        if isinstance(tooltip, str) and tooltip:
            parts.append('<div class="muted">' + escape_html(tooltip) + "</div>")
        edit_html = _render_edit_previews(
            item.get("text_edits"), rendered_reports, output_relative
        )
        if edit_html:
            parts.append(edit_html)
    elif kind == "document_link":
        range_obj = _dict(item.get("range"))
        line = _int_value(range_obj.get("start_line"), 0)
        character = _int_value(range_obj.get("start_character"), 0)
        workspace_path = item.get("workspace_path")
        raw_path = item.get("path")
        target = item.get("target")
        display_path = (
            workspace_path
            if isinstance(workspace_path, str) and workspace_path
            else raw_path
            if isinstance(raw_path, str) and raw_path
            else target
            if isinstance(target, str) and target
            else "(link)"
        )
        target_source = (
            workspace_path
            if isinstance(workspace_path, str) and workspace_path
            else raw_path
            if isinstance(raw_path, str) and raw_path
            else None
        )
        href = _report_href(target_source, line, rendered_reports, output_relative)
        parts.append(
            '<div class="resolved-summary">document link: <span class="muted">'
            + escape_html(f"{line + 1}:{character + 1}")
            + "</span> "
        )
        if href is not None:
            parts.append(
                '<a class="loc-link" href="'
                + escape_html(href)
                + '">'
                + escape_html(display_path)
                + "</a>"
            )
        else:
            parts.append(
                '<span class="loc-path">' + escape_html(display_path) + "</span>"
            )
        parts.append("</div>")
        if isinstance(target, str) and target and target != display_path:
            parts.append(
                '<div class="muted">target: <span class="loc-path">'
                + escape_html(target)
                + "</span></div>"
            )
        tooltip = item.get("tooltip")
        if isinstance(tooltip, str) and tooltip:
            parts.append('<div class="muted">' + escape_html(tooltip) + "</div>")
    else:
        parts.append(_render_json_block(item))
    parts.append("</div>")
    return "".join(parts)


def _render_resolved_section(
    report: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    entries = [
        entry for entry in _list(report.get("resolve_results")) if isinstance(entry, dict)
    ]
    parts = [
        '<section class="panel" data-section="resolved">',
        "<h2>Resolved Items</h2>",
    ]
    if not entries:
        parts.append('<p class="muted">No resolve results.</p>')
    for entry in entries:
        method = _str_or_empty(entry.get("method"))
        index = _int_value(entry.get("index"), 0)
        outcome = _dict(entry.get("outcome"))
        status = _str_or_empty(outcome.get("status")) or "unknown"
        safe_status = _safe_class_token(status)
        parts.append(
            '<div class="resolve-entry" data-method="'
            + escape_html(method)
            + '" data-index="'
            + str(index)
            + '" data-status="'
            + escape_html(status)
            + '"><h3><span class="resolve-method">'
            + escape_html(method)
            + "</span> "
            + '<span class="muted">#'
            + str(index)
            + '</span> <span class="status status-'
            + safe_status
            + '">'
            + escape_html(status)
            + "</span></h3>"
        )
        if status == "ok":
            result = outcome.get("result")
            if isinstance(result, dict):
                kind = _str_or_empty(result.get("kind"))
                if kind not in {"code_lens", "inlay_hint", "document_link"}:
                    kind = {
                        "codeLens/resolve": "code_lens",
                        "inlayHint/resolve": "inlay_hint",
                        "documentLink/resolve": "document_link",
                    }.get(method, kind)
                parts.append(
                    _render_resolve_item(
                        kind, result, rendered_reports, output_relative
                    )
                )
            else:
                parts.append(_render_json_block(result))
        elif outcome.get("error") is not None:
            parts.append(_render_error(outcome.get("error")))
        else:
            parts.append(
                '<p class="muted">status: ' + escape_html(status) + "</p>"
            )
        parts.append("</div>")
    parts.append("</section>")
    return "".join(parts)


def _render_result(
    method: str,
    result: Any,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    if not isinstance(result, dict):
        if result is None:
            return '<span class="muted">(no result)</span>'
        return _render_json_block(result)
    kind = result.get("kind")
    if kind == "hover" or method == "textDocument/hover":
        return _render_hover(result)
    if kind == "locations" or method in {
        "textDocument/definition",
        "textDocument/declaration",
        "textDocument/typeDefinition",
        "textDocument/implementation",
        "textDocument/references",
    }:
        return _render_locations(
            result.get("locations"), rendered_reports, output_relative
        )
    if kind == "highlights":
        return _render_highlights(result)
    if kind == "code_actions":
        return _render_actions(
            result.get("actions"), rendered_reports, output_relative
        )
    if kind == "completion":
        return _render_completion(result)
    if kind == "signature_help":
        return _render_signature_help(result)
    if kind == "edits":
        previews = result.get("edits")
        if not _list(previews):
            return '<p class="muted">No edits.</p>'
        return _render_edit_previews(previews, rendered_reports, output_relative)
    if kind == "prepare_rename":
        parts = ['<div class="prepare-rename">']
        if result.get("available"):
            parts.append("<p>Available</p>")
        else:
            parts.append('<p class="muted">Not available</p>')
        if result.get("placeholder"):
            parts.append(
                "<p>placeholder: "
                + escape_html(_str_or_empty(result.get("placeholder")))
                + "</p>"
            )
        range_obj = result.get("range")
        if isinstance(range_obj, dict):
            parts.append(
                "<p>range: "
                + escape_html(
                    f"{_int_value(range_obj.get('start_line')) + 1}:"
                    f"{_int_value(range_obj.get('start_character'))}"
                    f" - {_int_value(range_obj.get('end_line')) + 1}:"
                    f"{_int_value(range_obj.get('end_character'))}"
                )
                + "</p>"
            )
        parts.append("</div>")
        return "".join(parts)
    if kind == "linked_editing":
        parts = ['<div class="linked-editing">']
        if result.get("word_pattern"):
            parts.append(
                "<p>pattern: <code>"
                + escape_html(_str_or_empty(result.get("word_pattern")))
                + "</code></p>"
            )
        ranges = _list(result.get("ranges"))
        if ranges:
            parts.append('<ul class="details-list">')
            for range_obj in ranges:
                if not isinstance(range_obj, dict):
                    continue
                parts.append(
                    "<li>"
                    + escape_html(
                        f"{_int_value(range_obj.get('start_line')) + 1}:"
                        f"{_int_value(range_obj.get('start_character'))}"
                        f" - {_int_value(range_obj.get('end_line')) + 1}:"
                        f"{_int_value(range_obj.get('end_character'))}"
                    )
                    + "</li>"
                )
            parts.append("</ul>")
        parts.append("</div>")
        return "".join(parts)
    if kind == "document_symbols":
        return _render_document_symbols(result)
    if kind == "workspace_symbols":
        return _render_workspace_symbols(result, rendered_reports, output_relative)
    if kind == "semantic_tokens":
        return _render_semantic_tokens(result)
    if kind == "diagnostics":
        return _render_diagnostics_list(result.get("diagnostics"))
    if kind == "folding_ranges":
        return _render_folding_ranges(result)
    if kind == "code_lenses":
        return _render_code_lenses(result)
    if kind == "inlay_hints":
        return _render_inlay_hints(result)
    if kind == "document_links":
        return _render_document_links(result, rendered_reports, output_relative)
    if kind == "document_colors":
        return _render_colors(result)
    if kind == "selection_ranges":
        return _render_selection_ranges(result)
    if kind in {"code_lens", "inlay_hint", "document_link"}:
        return _render_resolve_item(
            kind, result, rendered_reports, output_relative
        )
    return _render_json_block(result)


def _render_error(error: Any) -> str:
    err = _dict(error)
    if not err:
        return ""
    message = _str_or_empty(err.get("message"))
    code = err.get("code")
    if code is not None and code != "":
        message = f"[{code}] {message}"
    data = err.get("data")
    parts = ['<pre class="error-message">' + escape_html(message) + "</pre>"]
    if data is not None:
        parts.append(_render_json_block(data))
    return "".join(parts)


def _render_outcome(
    method: str,
    outcome: Any,
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    data = _dict(outcome)
    status = _str_or_empty(data.get("status")) or "unknown"
    safe_status = _safe_class_token(status)
    parts = [
        '<div class="outcome outcome-'
        + safe_status
        + '" data-status="'
        + escape_html(status)
        + '">'
        + '<div class="outcome-head">'
        + '<span class="method">'
        + escape_html(method)
        + "</span>"
        + '<span class="status status-'
        + safe_status
        + '">'
        + escape_html(status)
        + "</span>"
        + "</div>"
        + '<div class="outcome-body">'
    ]
    if status == "ok":
        parts.append(
            _render_result(method, data.get("result"), rendered_reports, output_relative)
        )
    elif data.get("error") is not None:
        parts.append(_render_error(data.get("error")))
    else:
        parts.append('<span class="muted">status: ' + escape_html(status) + "</span>")
    parts.append("</div></div>")
    return "".join(parts)


def _render_probe_section(
    probe: dict[str, Any],
    report: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
    method_filter: str | None = None,
) -> str:
    probe_id = _str_or_empty(probe.get("probe_id"))
    kind = _str_or_empty(probe.get("kind")) or "probe"
    atom_index = _int_or_none(probe.get("atom_index"))
    atom_text: str | None = None
    if atom_index is not None:
        for atom in _list(report.get("atoms")):
            if (
                isinstance(atom, dict)
                and _int_or_none(atom.get("index")) == atom_index
            ):
                atom_text = _str_or_empty(atom.get("text"))
                break
    position = probe.get("position")
    range_value = probe.get("range")
    target_parts: list[str] = []
    if isinstance(position, list) and len(position) >= 2:
        target_parts.append(
            f"position {_int_value(position[0])}:{_int_value(position[1])}"
        )
    if isinstance(range_value, list) and len(range_value) >= 4:
        target_parts.append(
            "range "
            + ":".join(str(_int_value(part)) for part in range_value[:4])
        )
    if atom_text is not None:
        target_parts.append(f"atom `{atom_text}`")
    target_text = "; ".join(target_parts) if target_parts else kind
    results = _dict(probe.get("results"))
    methods = _sorted_string_keys(results)
    if method_filter is not None:
        methods = [method for method in methods if method == method_filter]
    parts = [
        '<section class="probe" data-probe="'
        + escape_html(probe_id)
        + '" data-kind="'
        + escape_html(kind)
        + '">'
        + '<h3 class="probe-id">'
        + escape_html(probe_id or "(probe)")
        + "</h3>"
        + '<div class="probe-target">'
        + escape_html(target_text)
        + "</div>"
    ]
    if not methods:
        if method_filter:
            parts.append(
                '<p class="muted">No result for '
                + escape_html(method_filter)
                + " at this probe.</p>"
            )
        else:
            parts.append('<p class="muted">No probe results.</p>')
    for method in methods:
        parts.append(
            _render_outcome(
                method, results.get(method), rendered_reports, output_relative
            )
        )
    parts.append("</section>")
    return "".join(parts)


def _probe_matches_position(probe: dict[str, Any], line: int, character: int) -> bool:
    position = probe.get("position")
    if isinstance(position, list) and len(position) >= 2:
        if _int_value(position[0]) == line and _int_value(position[1]) == character:
            return True
    range_value = probe.get("range")
    if isinstance(range_value, list) and len(range_value) >= 4:
        sl = _int_value(range_value[0])
        sc = _int_value(range_value[1])
        el = _int_value(range_value[2], sl)
        ec = _int_value(range_value[3], sc)
        if sl == line and sc == character:
            return True
        if (sl, sc) <= (line, character) <= (el, ec):
            return True
    return False


def _selection_probes(
    report: dict[str, Any], line: int, character: int
) -> list[dict[str, Any]]:
    exact_position: list[dict[str, Any]] = []
    range_start: list[dict[str, Any]] = []
    range_contains: list[dict[str, Any]] = []
    for probe in _list(report.get("probes")):
        if not isinstance(probe, dict):
            continue
        if probe.get("kind") == "position":
            position = probe.get("position")
            if (
                isinstance(position, list)
                and len(position) >= 2
                and _int_value(position[0]) == line
                and _int_value(position[1]) == character
            ):
                exact_position.append(probe)
            continue
        range_value = probe.get("range")
        if isinstance(range_value, list) and len(range_value) >= 4:
            sl = _int_value(range_value[0])
            sc = _int_value(range_value[1])
            el = _int_value(range_value[2], sl)
            ec = _int_value(range_value[3], sc)
            if sl == line and sc == character:
                range_start.append(probe)
            elif (sl, sc) <= (line, character) <= (el, ec):
                range_contains.append(probe)
    return exact_position + range_start + range_contains


def _find_action(
    probes: list[dict[str, Any]], action_index: int
) -> tuple[dict[str, Any], str, dict[str, Any], dict[str, Any], int] | None:
    for probe in probes:
        results = _dict(probe.get("results"))
        for method in _sorted_string_keys(results):
            outcome = results.get(method)
            if not isinstance(outcome, dict) or outcome.get("status") != "ok":
                continue
            result = _dict(outcome.get("result"))
            if result.get("kind") != "code_actions":
                continue
            for index, action in enumerate(_list(result.get("actions"))):
                if isinstance(action, dict) and index == action_index:
                    return probe, method, outcome, action, index
    return None


def _render_selected_action(
    found: tuple[dict[str, Any], str, dict[str, Any], dict[str, Any], int],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    probe, method, _outcome, action, index = found
    parts = [
        '<section class="selected-action" data-action-index="'
        + str(index)
        + '" data-probe="'
        + escape_html(_str_or_empty(probe.get("probe_id")))
        + '">'
        + "<h3>Selected code action: "
        + escape_html(_str_or_empty(action.get("title")) or "(untitled action)")
        + "</h3>"
        + '<div class="selection-meta">kind: '
        + escape_html(_str_or_empty(action.get("kind")) or "(none)")
        + (" · preferred" if action.get("preferred") else "")
        + " · method: "
        + escape_html(method)
        + "</div>"
    ]
    disabled = _dict(action.get("disabled"))
    if disabled.get("reason"):
        parts.append(
            '<p class="muted">Disabled: '
            + escape_html(_str_or_empty(disabled.get("reason")))
            + "</p>"
        )
    probe_position = _probe_position(probe)
    if probe_position is not None:
        probe_line, probe_character = probe_position
        href_parts = [f"pos={probe_line}:{probe_character}"]
        if method:
            href_parts.append("method=" + quote(method, safe="/._-"))
        href_parts.append("action=" + str(index))
        href = "#" + "&".join(href_parts)
        parts.append(
            '<p class="probe-link-row"><a class="probe-link" href="'
            + escape_html(href)
            + '" data-pos="'
            + f"{probe_line}:{probe_character}"
            + '" data-method="'
            + escape_html(method)
            + '">Back to probe at '
            + escape_html(f"{probe_line}:{probe_character}")
            + "</a></p>"
        )
    parts.append(
        '<div class="action-diagnostics"><div class="section-label">Diagnostics</div>'
    )
    diagnostics = _list(action.get("diagnostics"))
    if diagnostics:
        parts.append(_render_diagnostics_list(diagnostics))
    else:
        parts.append('<p class="muted">No diagnostics.</p>')
    parts.append("</div>")
    edit_html = _render_edit_previews(
        action.get("edit_preview"), rendered_reports, output_relative
    )
    if edit_html:
        parts.append('<div class="selected-edit-previews">' + edit_html + "</div>")
    command_html = _render_command(action.get("command"))
    if command_html:
        parts.append(command_html)
    parts.append("</section>")
    return "".join(parts)


def _render_selection_details(
    report: dict[str, Any],
    state: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    line = state["line"]
    character = state["character"]
    method = state["method"]
    action = state["action"]
    probes = _selection_probes(report, line, character)
    parts = [
        '<div class="selection-header">Selection line '
        + str(line)
        + ", character "
        + str(character)
        + "</div>"
    ]
    atom_text: str | None = None
    for atom in _list(report.get("atoms")):
        if (
            isinstance(atom, dict)
            and _int_value(atom.get("line")) == line
            and _int_value(atom.get("character")) == character
        ):
            atom_text = _str_or_empty(atom.get("text"))
            break
    if atom_text:
        parts.append(
            '<div class="selection-meta">atom: <code>'
            + escape_html(atom_text)
            + "</code></div>"
        )
    if action is not None:
        found = _find_action(probes, action)
        if found is not None:
            parts.append(
                _render_selected_action(found, rendered_reports, output_relative)
            )
        else:
            parts.append(
                '<p class="muted">No code action '
                + str(action)
                + " at this selection.</p>"
            )
    if method is not None:
        found_outcome: tuple[str, Any] | None = None
        for probe in probes:
            results = _dict(probe.get("results"))
            if method in results:
                found_outcome = (method, results.get(method))
                break
        if found_outcome is None:
            document_results = _dict(report.get("document_results"))
            if method in document_results:
                found_outcome = (method, document_results.get(method))
        if found_outcome is not None:
            parts.append(
                _render_outcome(
                    found_outcome[0],
                    found_outcome[1],
                    rendered_reports,
                    output_relative,
                )
            )
        else:
            parts.append(
                '<p class="muted">No result for '
                + escape_html(method)
                + " at this selection.</p>"
            )
        return "".join(parts)
    if not probes:
        parts.append(
            '<p class="muted">No probe at line '
            + str(line)
            + ", character "
            + str(character)
            + ".</p>"
        )
        return "".join(parts)
    for probe in probes:
        parts.append(
            _render_probe_section(
                probe, report, rendered_reports, output_relative, method_filter=None
            )
        )
    return "".join(parts)


def _render_all_details(
    report: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    probes = [probe for probe in _list(report.get("probes")) if isinstance(probe, dict)]
    if not probes:
        return '<div class="details-empty"><p>No probes were recorded.</p></div>'
    parts = ['<div class="all-probes">']
    for probe in probes:
        parts.append(
            _render_probe_section(
                probe, report, rendered_reports, output_relative, method_filter=None
            )
        )
    parts.append("</div>")
    return "".join(parts)


def _render_default_details(report: dict[str, Any]) -> str:
    summary = _dict(report.get("summary"))
    parts = [
        '<div class="details-empty">'
        "<p>Click a token, diagnostic, lens, or action chip to inspect server "
        "responses. Use “Show all probes” to view every probe outcome.</p>"
    ]
    if summary:
        parts.append('<ul class="details-list">')
        for key in _sorted_string_keys(summary):
            parts.append(
                "<li>"
                + escape_html(key)
                + ": "
                + escape_html(str(summary.get(key)))
                + "</li>"
            )
        parts.append("</ul>")
    parts.append("</div>")
    return "".join(parts)


# -- left and right sections -----------------------------------------------


def _render_summary_section(report: dict[str, Any]) -> str:
    summary = _dict(report.get("summary"))
    counts_parts = []
    for key in ("ok", "error", "timeout", "not_advertised"):
        counts_parts.append(
            f"<tr><th>{escape_html(key)}</th><td>{escape_html(str(summary.get(key, 0)))}</td></tr>"
        )
    for key in _sorted_string_keys(summary):
        if key in {"ok", "error", "timeout", "not_advertised", "truncated"}:
            continue
        counts_parts.append(
            f"<tr><th>{escape_html(key)}</th><td>{escape_html(str(summary[key]))}</td></tr>"
        )
    total_atoms = _int_value(report.get("total_atoms"), 0)
    probes_issued = _int_value(report.get("probes_issued"), 0)
    parts = [
        '<section class="panel" data-section="summary">',
        "<h2>Summary</h2>",
        '<p class="summary-totals">Probes issued: '
        + str(probes_issued)
        + " · Total atoms: "
        + str(total_atoms)
        + "</p>",
    ]
    truncated = bool(report.get("truncated")) or bool(summary.get("truncated"))
    if truncated:
        parts.append(
            '<div class="truncation-warning" role="status">Report truncated: '
            + str(total_atoms)
            + " atoms total, "
            + str(probes_issued)
            + " probed.</div>"
        )
    parts.append('<table class="data-table"><tbody>' + "".join(counts_parts) + "</tbody></table>")
    parts.append("</section>")
    return "".join(parts)


def _render_symbols_section(
    report: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    outcome = _dict(report.get("document_results")).get(
        "textDocument/documentSymbol"
    )
    parts = ['<section class="panel" data-section="symbols">', "<h2>Symbols</h2>"]
    if not isinstance(outcome, dict):
        parts.append('<p class="muted">No document symbol result.</p>')
    elif outcome.get("status") != "ok":
        parts.append(_render_document_outcome_failure(outcome, "No document symbol result."))
    else:
        result = _dict(outcome.get("result"))
        tree = _render_symbol_items(
            result.get("symbols"), rendered_reports, output_relative
        )
        if tree:
            parts.append(tree)
        else:
            parts.append('<p class="muted">No document symbols.</p>')
    parts.append("</section>")
    return "".join(parts)


def _render_diagnostics_section(report: dict[str, Any]) -> str:
    diagnostics = [
        diag for diag in _list(report.get("diagnostics")) if isinstance(diag, dict)
    ]
    parts = [
        '<section class="panel" data-section="diagnostics">',
        "<h2>Diagnostics</h2>",
    ]
    if not diagnostics:
        parts.append('<p class="muted">No diagnostics.</p>')
        parts.append("</section>")
        return "".join(parts)
    parts.append('<ul class="diagnostics-list">')
    for diag in diagnostics:
        range_obj = _dict(diag.get("range"))
        start = _dict(range_obj.get("start"))
        end = _dict(range_obj.get("end"))
        sl = _int_value(start.get("line"), 0)
        sc = _int_value(start.get("character"), 0)
        el = _int_value(end.get("line"), sl)
        ec = _int_value(end.get("character"), sc)
        severity = _severity_name(diag.get("severity"))
        message = _str_or_empty(diag.get("message"))
        code = diag.get("code")
        source = diag.get("source")
        parts.append(
            '<li class="diag-item" data-pos="'
            + f"{sl}:{sc}"
            + '">'
            + '<a href="#pos='
            + f"{sl}:{sc}"
            + '" data-pos="'
            + f"{sl}:{sc}"
            + '">'
            + escape_html(
                f"{_str_or_empty(report.get('path')) or '(file)'}:{sl + 1}:{sc + 1}"
            )
            + "</a> "
            + '<span class="badge diag-'
            + severity
            + '">'
            + escape_html(severity)
            + "</span> "
            + escape_html(message)
        )
        if code is not None:
            parts.append(" <code>" + escape_html(str(code)) + "</code>")
        if isinstance(source, str) and source:
            parts.append(' <span class="muted">(' + escape_html(source) + ")</span>")
        parts.append(
            ' <span class="muted">'
            + escape_html(f"{sl + 1}:{sc + 1}-{el + 1}:{ec + 1}")
            + "</span></li>"
        )
    parts.append("</ul></section>")
    return "".join(parts)


def _render_locations_section(
    report: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    parts = [
        '<section class="panel" data-section="locations">',
        "<h2>Locations</h2>",
    ]
    found_any = False
    for probe in _list(report.get("probes")):
        if not isinstance(probe, dict):
            continue
        probe_id = _str_or_empty(probe.get("probe_id"))
        results = _dict(probe.get("results"))
        for method in _sorted_string_keys(results):
            outcome = results.get(method)
            if not isinstance(outcome, dict) or outcome.get("status") != "ok":
                continue
            result = _dict(outcome.get("result"))
            kind = result.get("kind")
            if kind != "locations":
                continue
            locations = result.get("locations")
            if not _list(locations):
                continue
            found_any = True
            parts.append(
                '<div class="probe-location-group" data-probe="'
                + escape_html(probe_id)
                + '"><h3>'
                + escape_html(probe_id)
                + " · "
                + escape_html(method)
                + "</h3>"
                + _render_locations(locations, rendered_reports, output_relative)
                + "</div>"
            )
    if not found_any:
        parts.append('<p class="muted">No probe locations.</p>')
    parts.append("</section>")
    return "".join(parts)


def _render_capabilities_section(report: dict[str, Any]) -> str:
    capabilities = _dict(report.get("capabilities"))
    base = _dict(capabilities.get("base"))
    registered = _dict(capabilities.get("registered"))
    unprobed = [
        _str_or_empty(item) for item in _list(capabilities.get("unprobed"))
    ]

    def capability_supported(capability: str) -> bool:
        parts = capability.split(".")
        value: Any = base
        for part in parts:
            if not isinstance(value, dict) or part not in value:
                return False
            value = value[part]
        if isinstance(value, dict):
            return True
        return bool(value)

    def method_advertised(method: str, capability: str) -> bool:
        if method in registered:
            return bool(registered[method])
        return capability_supported(capability)

    probes = [
        probe for probe in _list(report.get("probes")) if isinstance(probe, dict)
    ]
    document_results = _dict(report.get("document_results"))
    resolve_results = _list(report.get("resolve_results"))
    workspace_results = _list(report.get("workspace_results"))

    def method_probed(method: str) -> bool:
        if method in document_results:
            return True
        if method == "workspace/symbol" and workspace_results:
            return True
        for entry in resolve_results:
            if isinstance(entry, dict) and entry.get("method") == method:
                return True
        for probe in probes:
            results = _dict(probe.get("results"))
            if method in results:
                return True
        return False

    parts = [
        '<section class="panel" data-section="capabilities">',
        "<h2>Capabilities</h2>",
        '<table class="data-table capabilities-table">',
        "<thead><tr><th>Method</th><th>Capability</th><th>Status</th></tr></thead><tbody>",
    ]
    for spec in _METHODS:
        method = getattr(spec, "method", None)
        capability = getattr(spec, "capability", "")
        label = getattr(spec, "label", method)
        if not isinstance(method, str):
            continue
        advertised = method_advertised(method, capability)
        if not advertised:
            status = "not advertised"
            status_class = "cap-not-advertised"
        elif method_probed(method):
            status = "advertised / probed"
            status_class = "status-advertised-probed"
        else:
            status = "advertised / not probed"
            status_class = "status-not-probed"
        parts.append(
            '<tr data-method="'
            + escape_html(method)
            + '" title="'
            + escape_html(_str_or_empty(label))
            + '"><td>'
            + escape_html(method)
            + "</td><td>"
            + escape_html(_str_or_empty(capability))
            + '</td><td class="'
            + status_class
            + '">'
            + escape_html(status)
            + "</td></tr>"
        )
    for capability in unprobed:
        parts.append(
            '<tr class="capability-unprobed" data-capability="'
            + escape_html(capability)
            + '"><td>(unregistered)</td><td>'
            + escape_html(capability)
            + '</td><td class="status-not-probed">advertised / not probed</td></tr>'
        )
    parts.append("</tbody></table></section>")
    return "".join(parts)


def _document_section_outcome(
    report: dict[str, Any], method: str
) -> dict[str, Any] | None:
    outcome = _dict(report.get("document_results")).get(method)
    return outcome if isinstance(outcome, dict) else None


def _render_document_outcome_failure(
    outcome: dict[str, Any] | None, empty_text: str
) -> str:
    if outcome is None:
        return '<p class="muted">' + escape_html(empty_text) + "</p>"
    status = _str_or_empty(outcome.get("status")) or "unknown"
    if status == "ok":
        return ""
    safe_status = _safe_class_token(status)
    parts = [
        '<p class="doc-status status-'
        + safe_status
        + '">status: '
        + escape_html(status)
        + "</p>"
    ]
    if outcome.get("error") is not None:
        parts.append(_render_error(outcome.get("error")))
    return "".join(parts)


def _render_document_panel(
    report: dict[str, Any],
    *,
    section: str,
    title: str,
    method: str,
    renderer: Any,
    empty_text: str,
) -> str:
    outcome = _document_section_outcome(report, method)
    parts = [
        '<section class="panel" data-section="' + escape_html(section) + '">',
        "<h2>" + escape_html(title) + "</h2>",
    ]
    if outcome is None:
        parts.append('<p class="muted">' + escape_html(empty_text) + "</p>")
    elif outcome.get("status") != "ok":
        parts.append(_render_document_outcome_failure(outcome, empty_text))
    else:
        result = outcome.get("result")
        if isinstance(result, dict):
            parts.append(renderer(result))
        else:
            parts.append('<p class="muted">' + escape_html(empty_text) + "</p>")
    parts.append("</section>")
    return "".join(parts)


def _render_links_section(
    report: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    outcome = _document_section_outcome(report, "textDocument/documentLink")
    parts = [
        '<section class="panel" data-section="links">',
        "<h2>Document Links</h2>",
    ]
    if outcome is None:
        parts.append('<p class="muted">No document link result.</p>')
    elif outcome.get("status") != "ok":
        parts.append(
            _render_document_outcome_failure(outcome, "No document link result.")
        )
    else:
        result = outcome.get("result")
        if isinstance(result, dict):
            parts.append(
                _render_document_links(result, rendered_reports, output_relative)
            )
        else:
            parts.append('<p class="muted">No document link result.</p>')
    parts.append("</section>")
    return "".join(parts)


def _render_workspace_section(
    report: dict[str, Any],
    rendered_reports: Mapping[str, str] | None,
    output_relative: str | None,
) -> str:
    entries = [
        entry for entry in _list(report.get("workspace_results")) if isinstance(entry, dict)
    ]
    parts = [
        '<section class="panel" data-section="workspace-symbols">',
        "<h2>Workspace Symbols</h2>",
    ]
    if not entries:
        parts.append('<p class="muted">No workspace symbol results.</p>')
    for entry in entries:
        query = _str_or_empty(entry.get("query"))
        outcome = _dict(entry.get("outcome"))
        status = _str_or_empty(outcome.get("status")) or "unknown"
        parts.append(
            '<div class="workspace-result"><h3>query: '
            + escape_html(query)
            + " ("
            + escape_html(status)
            + ")</h3>"
        )
        if status == "ok":
            result = _dict(outcome.get("result"))
            parts.append(
                _render_workspace_symbols(
                    result, rendered_reports, output_relative
                )
            )
        elif outcome.get("error") is not None:
            parts.append(_render_error(outcome.get("error")))
        parts.append("</div>")
    parts.append("</section>")
    return "".join(parts)


def _render_server_log_section(report: dict[str, Any]) -> str:
    entries = [
        entry for entry in _list(report.get("server_log")) if isinstance(entry, dict)
    ]
    parts = [
        '<section class="panel" data-section="server-log">',
        "<h2>Server Log</h2>",
    ]
    if not entries:
        parts.append('<p class="muted">No server log entries.</p>')
    for entry in entries:
        level = _str_or_empty(entry.get("level")) or "info"
        message = _str_or_empty(entry.get("message"))
        parts.append(
            '<div class="log-entry log-'
            + _safe_class_token(level)
            + '">['
            + escape_html(level)
            + "] "
            + escape_html(message)
            + "</div>"
        )
    parts.append("</section>")
    return "".join(parts)


def _render_errors_section(report: dict[str, Any]) -> str:
    errors = [_str_or_empty(item) for item in _list(report.get("errors"))]
    parts = ['<section class="panel" data-section="errors">', "<h2>Errors</h2>"]
    if not errors:
        parts.append('<p class="muted">No errors recorded.</p>')
    else:
        parts.append('<ul class="error-list">')
        for error in errors:
            parts.append("<li>" + escape_html(error) + "</li>")
        parts.append("</ul>")
    parts.append("</section>")
    return "".join(parts)


def _render_header(report: dict[str, Any], bundle_title: str) -> str:
    server_info = _dict(report.get("server_info"))
    server_name = _str_or_empty(server_info.get("name"))
    server_version = _str_or_empty(server_info.get("version"))
    server_parts = [part for part in (server_name, server_version) if part]
    server_text = " ".join(server_parts) if server_parts else "Unknown server"
    uri = _str_or_empty(report.get("uri"))
    language_id = _str_or_empty(report.get("language_id"))
    path = _str_or_empty(report.get("path"))
    parts = [
        '<header class="report-header">',
        "<h1>" + escape_html(bundle_title) + "</h1>",
        '<p class="file-path">' + escape_html(path or "(unknown file)") + "</p>",
        '<p class="server-info">' + escape_html(server_text) + "</p>",
    ]
    meta_parts = []
    if language_id:
        meta_parts.append("language: " + escape_html(language_id))
    if uri:
        meta_parts.append("uri: " + escape_html(uri))
    if meta_parts:
        parts.append('<p class="muted">' + " · ".join(meta_parts) + "</p>")
    parts.append("</header>")
    return "".join(parts)


def render_report(
    file_report: dict[str, Any],
    *,
    state: dict[str, Any] | None = None,
    rendered_reports: Mapping[str, str] | None = None,
    output_relative: str | None = None,
    bundle_title: str = "LSP Workbench",
) -> str:
    """Render a complete standalone three-column HTML report for one file."""
    report = file_report if isinstance(file_report, dict) else {}
    normalized_state = _normalize_state(state)
    truncated = bool(report.get("truncated")) or bool(
        _dict(report.get("summary")).get("truncated")
    )
    text = _str_or_empty(report.get("text"))
    lines = split_lines_content(text)
    index = LineIndex.from_text(text)
    source_html = _build_source_html(report, lines, index, normalized_state)
    style_css = _asset_text("style.css")
    app_js = _asset_text("app.js")

    left_parts = [_render_header(report, bundle_title)]
    left_parts.append(_render_summary_section(report))
    left_parts.append(
        _render_symbols_section(report, rendered_reports, output_relative)
    )
    left_parts.append(_render_diagnostics_section(report))
    left_parts.append(
        _render_locations_section(report, rendered_reports, output_relative)
    )
    left_parts.append(
        _render_document_panel(
            report,
            section="lenses",
            title="Code Lenses",
            method="textDocument/codeLens",
            renderer=_render_code_lenses,
            empty_text="No code lens result.",
        )
    )
    left_parts.append(
        _render_document_panel(
            report,
            section="inlays",
            title="Inlay Hints",
            method="textDocument/inlayHint",
            renderer=_render_inlay_hints,
            empty_text="No inlay hint result.",
        )
    )
    left_parts.append(
        _render_links_section(report, rendered_reports, output_relative)
    )
    left_parts.append(
        _render_resolved_section(report, rendered_reports, output_relative)
    )
    left_parts.append(
        _render_document_panel(
            report,
            section="colors",
            title="Document Colors",
            method="textDocument/documentColor",
            renderer=_render_colors,
            empty_text="No document color result.",
        )
    )
    left_parts.append(
        _render_document_panel(
            report,
            section="folding",
            title="Folding Ranges",
            method="textDocument/foldingRange",
            renderer=_render_folding_ranges,
            empty_text="No folding range result.",
        )
    )
    left_parts.append(
        _render_workspace_section(report, rendered_reports, output_relative)
    )
    left_parts.append(_render_capabilities_section(report))
    left_parts.append(_render_server_log_section(report))
    left_parts.append(_render_errors_section(report))

    if normalized_state["mode"] == "all":
        details_html = _render_all_details(
            report, rendered_reports, output_relative
        )
    elif normalized_state["mode"] == "selection":
        details_html = _render_selection_details(
            report, normalized_state, rendered_reports, output_relative
        )
    else:
        details_html = _render_default_details(report)

    path = _str_or_empty(report.get("path")) or "(unknown file)"
    document_title = f"{bundle_title} — {path}"
    state_json = _json_for_script(normalized_state)
    data_json = _json_for_script(report)
    truncated_attr = ' data-truncated="true"' if truncated else ""
    main_html = (
        '<main class="lsp-report" data-state="'
        + normalized_state["mode"]
        + '"'
        + truncated_attr
        + ">"
        + '<section class="column column-left">'
        + "".join(left_parts)
        + "</section>"
        + '<section class="column column-middle">'
        + '<div class="column-header"><h2>Source</h2><span class="file-label">'
        + escape_html(path)
        + "</span></div>"
        + '<div class="source-lines" data-section="source">'
        + source_html
        + "</div></section>"
        + '<section class="column column-right" data-section="details">'
        + '<div class="column-header"><h2>Details</h2>'
        + '<button type="button" class="mode-toggle" id="toggle-all">Show all probes</button>'
        + "</div>"
        + '<div id="details-content">'
        + details_html
        + "</div></section>"
        + "</main>"
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>"
        + escape_html(document_title)
        + "</title>\n"
        "<style>"
        + style_css
        + "</style>\n"
        "</head>\n"
        "<body>\n"
        + main_html
        + "\n"
        + '<script id="lsp-data" type="application/json">'
        + data_json
        + "</script>\n"
        + '<script id="lsp-state" type="application/json">'
        + state_json
        + "</script>\n"
        + "<script>"
        + app_js
        + "</script>\n"
        "</body>\n"
        "</html>\n"
    )
