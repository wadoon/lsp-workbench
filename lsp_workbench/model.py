"""Normalization of LSP results, semantic tokens, locations, and edit previews."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

from lsprotocol.types import Position, Range

from lsp_workbench.scrub import WorkspaceScrubber
from lsp_workbench.text import LineIndex


@dataclass
class NormalizeContext:
    """Workspace context used while normalizing server results."""

    root: Path
    scrubber: WorkspaceScrubber
    allow_external_snippets: bool = False
    index_cache: dict[Path, LineIndex] = field(default_factory=dict)
    read_text: Callable[[Path], str] | None = None


# -- basic coercion helpers ----------------------------------------------


def _int_value(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coord(value: Any) -> int:
    return max(0, _int_value(value, 0))


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _int_list(value: Any) -> list[int]:
    if not isinstance(value, (list, tuple)):
        return []
    result = []
    for item in value:
        number = _int_or_none(item)
        if number is not None:
            result.append(number)
    return result


def _number(value: Any, default: float = 0.0) -> int | float:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _range_values(range_obj: Any) -> tuple[int, int, int, int]:
    if not isinstance(range_obj, dict):
        return (0, 0, 0, 0)
    start = range_obj.get("start")
    end = range_obj.get("end")
    if not isinstance(start, dict):
        start = {}
    if not isinstance(end, dict):
        end = {}
    return (
        _coord(start.get("line")),
        _coord(start.get("character")),
        _coord(end.get("line")),
        _coord(end.get("character")),
    )


def _canonical_range(range_obj: Any) -> dict[str, Any]:
    sl, sc, el, ec = _range_values(range_obj)
    return {
        "start": {"line": sl, "character": sc},
        "end": {"line": el, "character": ec},
    }


def _flat_range(range_obj: Any) -> dict[str, int]:
    sl, sc, el, ec = _range_values(range_obj)
    return {
        "start_line": sl,
        "start_character": sc,
        "end_line": el,
        "end_character": ec,
    }


# -- scrubbing and JSON helpers ------------------------------------------


def _scrub_optional(ctx: NormalizeContext, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    return ctx.scrubber.scrub_text(value)


def _scrub_str(ctx: NormalizeContext, value: Any, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        value = str(value)
    return ctx.scrubber.scrub_text(value)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _scrub_value(ctx: NormalizeContext, value: Any) -> Any:
    return _jsonable(ctx.scrubber.scrub(value))


def _text_content(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if "value" in value:
            inner = value.get("value")
            return None if inner is None else str(inner)
        return None
    return str(value)


def _as_list(result: Any) -> list[Any]:
    if result is None:
        return []
    if isinstance(result, (list, tuple)):
        return list(result)
    if isinstance(result, dict):
        return [result]
    return []


def _first_dict(result: Any) -> dict[str, Any] | None:
    if isinstance(result, dict):
        return result
    if isinstance(result, (list, tuple)):
        for item in result:
            if isinstance(item, dict):
                return item
    return None


# -- paths, reading, and snippets ----------------------------------------


def _uri_to_path(uri: Any) -> tuple[str | None, Path | None]:
    """Resolve a ``file:`` URI into a raw path string and ``Path``."""
    if not isinstance(uri, str) or not uri:
        return None, None
    try:
        parsed = urlparse(uri)
    except ValueError:
        return None, None
    if parsed.scheme.lower() != "file":
        return None, None
    raw = unquote(parsed.path or "")
    if len(raw) >= 3 and raw[0] == "/" and raw[1].isalpha() and raw[2] == ":":
        drive_path = raw[1:]
        return drive_path, Path(drive_path)
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        unc_path = "//" + parsed.netloc + raw
        return unc_path, Path(unc_path)
    if not raw:
        return None, None
    normalized = os.path.normpath(os.path.abspath(raw))
    return normalized, Path(normalized)


def _workspace_path(raw_path: str | None, path_obj: Path | None, ctx: NormalizeContext) -> str | None:
    if raw_path is None or path_obj is None:
        return None
    root_abs = Path(os.path.abspath(str(ctx.root)))
    candidates: list[tuple[Path, Path]] = [(path_obj, root_abs)]
    try:
        root_resolved = ctx.root.resolve()
        path_resolved = path_obj.resolve()
    except OSError:
        pass
    else:
        candidates.append((path_resolved, root_resolved))
    for candidate, root in candidates:
        try:
            if candidate.is_relative_to(root):
                relative = candidate.relative_to(root).as_posix()
                return relative if relative else "."
        except ValueError:
            continue
    return None


def _get_index(ctx: NormalizeContext, path: Path) -> LineIndex | None:
    cached = ctx.index_cache.get(path)
    if cached is not None:
        return cached
    text: Any = None
    if ctx.read_text is not None:
        try:
            text = ctx.read_text(path)
        except Exception:
            text = None
    else:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            text = None
    if not isinstance(text, str):
        if text is None:
            return None
        text = str(text)
    index = LineIndex.from_text(text)
    ctx.index_cache[path] = index
    return index


def _effective_line_count(index: LineIndex) -> int:
    count = index.line_count
    if count > 1 and index.line_text(count - 1) == "":
        count -= 1
    return count


def _snippet_for(index: LineIndex, start_line: int, end_line: int) -> str:
    count = _effective_line_count(index)
    if count <= 0:
        return ""
    last = count - 1
    first = min(max(0, start_line - 1), last)
    final = min(last, max(first, end_line + 1))
    return "\n".join(index.line_text(line) for line in range(first, final + 1))


def _slice_text(index: LineIndex, start: int, end: int) -> str:
    """Extract source text between Python offsets, preserving line endings."""
    if end <= start:
        return ""
    parts: list[str] = []
    count = index.line_count
    for line_number in range(count):
        line_start = index.line_offset(line_number)
        content = index.line_text(line_number)
        content_end = line_start + len(content)
        if content_end > start and line_start < end:
            a = max(start, line_start)
            b = min(end, content_end)
            if b > a:
                parts.append(content[a - line_start : b - line_start])
        if line_number < count - 1:
            next_start = index.line_offset(line_number + 1)
            a = max(start, content_end)
            b = min(end, next_start)
            if b > a:
                separator = "\r\n" if next_start - content_end == 2 else "\n"
                parts.append(separator[a - content_end : b - content_end])
    return "".join(parts)


def resolve_location(uri: str, range_dict: dict[str, Any], ctx: NormalizeContext) -> dict[str, Any]:
    """Resolve an LSP location into a path, workspace path, range, and snippet."""
    start_line, start_character, end_line, end_character = _range_values(range_dict)
    raw_path, path_obj = _uri_to_path(uri)
    workspace_path = _workspace_path(raw_path, path_obj, ctx)
    in_workspace = workspace_path is not None
    index = None
    if path_obj is not None and (in_workspace or ctx.allow_external_snippets):
        index = _get_index(ctx, path_obj)
    if index is not None:
        snippet = _snippet_for(index, start_line, end_line)
        readable = True
    else:
        snippet = None
        readable = False
    if isinstance(uri, str):
        uri_value = _scrub_str(ctx, uri)
    else:
        uri_value = ""
    return {
        "uri": uri_value,
        "path": raw_path,
        "workspace_path": workspace_path,
        "line": start_line,
        "character": start_character,
        "end_line": end_line,
        "end_character": end_character,
        "snippet": snippet,
        "in_workspace": in_workspace,
        "readable": readable,
    }


# -- edit previews -------------------------------------------------------


def _edit_uri(edit: dict[str, Any]) -> str | None:
    uri = edit.get("uri")
    if isinstance(uri, str):
        return uri
    document = edit.get("textDocument")
    if isinstance(document, dict) and isinstance(document.get("uri"), str):
        return document["uri"]
    return None


def _edit_new_text(edit: dict[str, Any]) -> tuple[str, bool]:
    snippet = edit.get("snippet")
    if isinstance(snippet, dict) and "value" in snippet:
        value = snippet.get("value")
        return ("" if value is None else str(value)), True
    if isinstance(snippet, str):
        return snippet, True
    new_text = edit.get("newText")
    if new_text is None:
        return "", False
    if not isinstance(new_text, str):
        new_text = str(new_text)
    return new_text, False


def _text_edit_previews(edit: Any, uri: Any, ctx: NormalizeContext) -> list[dict[str, Any]]:
    if not isinstance(edit, dict):
        return []
    start_line, start_character, end_line, end_character = _range_values(edit.get("range"))
    new_text, is_snippet = _edit_new_text(edit)
    raw_path: str | None = None
    workspace_path: str | None = None
    path_obj: Path | None = None
    if uri is not None:
        raw_path, path_obj = _uri_to_path(uri)
        workspace_path = _workspace_path(raw_path, path_obj, ctx)
    old_text: str | None = None
    if path_obj is not None and workspace_path is not None:
        index = _get_index(ctx, path_obj)
        if index is not None:
            start_offset, end_offset = index.range_offsets(
                Range(
                    Position(start_line, start_character),
                    Position(end_line, end_character),
                )
            )
            old_text = _slice_text(index, start_offset, end_offset)
    if is_snippet:
        kind = "snippet"
    elif start_line == end_line and start_character == end_character and new_text != "":
        kind = "insert"
    elif new_text == "" and old_text is not None and old_text != "":
        kind = "delete"
    else:
        kind = "replace"
    return [
        {
            "uri": _scrub_optional(ctx, uri),
            "path": raw_path,
            "workspace_path": workspace_path,
            "start_line": start_line,
            "start_character": start_character,
            "end_line": end_line,
            "end_character": end_character,
            "old_text": old_text,
            "new_text": new_text,
            "kind": kind,
        }
    ]


def normalize_edit(
    edit: dict[str, Any],
    ctx: NormalizeContext,
    default_uri: str | None = None,
) -> list[dict[str, Any]]:
    """Normalize a TextEdit, list of TextEdits, or WorkspaceEdit into previews.

    ``default_uri`` supplies the target document for bare ``TextEdit`` results
    (formatting/rangeFormatting) that carry no URI themselves.
    """
    if edit is None:
        return []
    if isinstance(edit, (list, tuple)):
        previews: list[dict[str, Any]] = []
        for item in edit:
            previews.extend(normalize_edit(item, ctx, default_uri))
        return previews
    if not isinstance(edit, dict):
        return []
    if "changes" in edit or "documentChanges" in edit:
        previews = []
        changes = edit.get("changes")
        if isinstance(changes, dict):
            for uri, edits in changes.items():
                if isinstance(edits, (list, tuple)):
                    for text_edit in edits:
                        previews.extend(_text_edit_previews(text_edit, uri, ctx))
        document_changes = edit.get("documentChanges")
        if isinstance(document_changes, (list, tuple)):
            for change in document_changes:
                if not isinstance(change, dict):
                    continue
                edits = change.get("edits")
                if isinstance(edits, (list, tuple)):
                    document = change.get("textDocument")
                    uri = document.get("uri") if isinstance(document, dict) else None
                    if not isinstance(uri, str):
                        raw_uri = change.get("uri")
                        uri = raw_uri if isinstance(raw_uri, str) else None
                    if uri is None:
                        uri = default_uri
                    for text_edit in edits:
                        previews.extend(_text_edit_previews(text_edit, uri, ctx))
                # Resource operations (create/rename/delete) are skipped safely:
                # edits and commands are previewed, never applied.
        return previews
    if isinstance(edit.get("textDocument"), dict) and isinstance(
        edit.get("edits"), (list, tuple)
    ):
        document = edit["textDocument"]
        uri = document.get("uri")
        if not isinstance(uri, str):
            uri = default_uri
        previews = []
        for text_edit in edit["edits"]:
            previews.extend(_text_edit_previews(text_edit, uri, ctx))
        return previews
    if "range" in edit or "newText" in edit or "snippet" in edit:
        uri = _edit_uri(edit)
        if uri is None:
            uri = default_uri
        return _text_edit_previews(edit, uri, ctx)
    return []


def normalize_edits(
    method: str,
    result: Any,
    ctx: NormalizeContext,
    document_uri: str | None = None,
) -> dict[str, Any]:
    """Normalize formatting or rename edit results into preview dicts."""
    return {
        "kind": "edits",
        "edits": normalize_edit(result, ctx, default_uri=document_uri),
    }


# -- hover and locations -------------------------------------------------


def _hover_content(contents: Any) -> tuple[str | None, str | None]:
    if contents is None:
        return None, None
    if isinstance(contents, str):
        return contents, None
    if isinstance(contents, dict):
        kind = contents.get("kind")
        if kind in ("markdown", "plaintext"):
            value = contents.get("value")
            text = "" if value is None else str(value)
            return (None, text) if kind == "plaintext" else (text, None)
        language = contents.get("language")
        value = contents.get("value")
        if language and value is not None:
            return f"```{language}\n{value}\n```", None
        if value is not None:
            return str(value), None
        return None, None
    if isinstance(contents, (list, tuple)):
        markdown_parts: list[str] = []
        plain_parts: list[str] = []
        for item in contents:
            markdown, plain = _hover_content(item)
            if markdown is not None:
                markdown_parts.append(markdown)
            if plain is not None:
                plain_parts.append(plain)
        if markdown_parts:
            if plain_parts:
                markdown_parts.extend(plain_parts)
            return "\n\n".join(markdown_parts), None
        if plain_parts:
            return None, "\n".join(plain_parts)
        return None, None
    return None, None


def normalize_hover(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    markdown: str | None = None
    plaintext: str | None = None
    range_value: dict[str, int] | None = None
    if isinstance(result, dict):
        markdown, plaintext = _hover_content(result.get("contents"))
        if markdown is not None:
            markdown = _scrub_str(ctx, markdown)
        if plaintext is not None:
            plaintext = _scrub_str(ctx, plaintext)
        raw_range = result.get("range")
        if isinstance(raw_range, dict):
            range_value = _flat_range(raw_range)
    return {
        "kind": "hover",
        "markdown": markdown,
        "plaintext": plaintext,
        "range": range_value,
    }


def _location_from_item(item: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    if "targetUri" in item:
        raw_uri = item.get("targetUri")
        uri = raw_uri if isinstance(raw_uri, str) else ""
        range_obj = item.get("targetSelectionRange")
        if not isinstance(range_obj, dict):
            range_obj = item.get("targetRange")
        resolved = resolve_location(uri, range_obj, ctx)
        origin = item.get("originSelectionRange")
        resolved["origin_selection_range"] = (
            _flat_range(origin) if isinstance(origin, dict) else None
        )
        target_range = item.get("targetRange")
        resolved["target_range"] = (
            _flat_range(target_range) if isinstance(target_range, dict) else None
        )
        target_selection = item.get("targetSelectionRange")
        resolved["target_selection_range"] = (
            _flat_range(target_selection) if isinstance(target_selection, dict) else None
        )
        return resolved
    uri = item.get("uri")
    if not isinstance(uri, str):
        return None
    return resolve_location(uri, item.get("range"), ctx)


def normalize_locations(
    method: str, result: Any, ctx: NormalizeContext
) -> dict[str, Any]:
    if method == "textDocument/documentHighlight":
        highlights: list[dict[str, Any]] = []
        for item in _as_list(result):
            if not isinstance(item, dict):
                continue
            entry = _flat_range(item.get("range"))
            entry["kind"] = _int_or_none(item.get("kind"))
            highlights.append(entry)
        return {"kind": "highlights", "highlights": highlights}
    locations: list[dict[str, Any]] = []
    for item in _as_list(result):
        location = _location_from_item(item, ctx)
        if location is not None:
            locations.append(location)
    return {"kind": "locations", "locations": locations}


# -- symbols -------------------------------------------------------------


def _symbol_location_fields(location: dict[str, Any]) -> dict[str, Any]:
    return {
        "workspace_path": location["workspace_path"],
        "path": location["path"],
        "uri": location["uri"],
        "line": location["line"],
        "character": location["character"],
        "end_line": location["end_line"],
        "end_character": location["end_character"],
        "snippet": location["snippet"],
        "in_workspace": location["in_workspace"],
        "readable": location["readable"],
    }


def _normalize_document_symbol(
    item: Any, ctx: NormalizeContext
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    if "location" in item and "range" not in item and "selectionRange" not in item:
        raw_location = item.get("location")
        if isinstance(raw_location, dict):
            raw_uri = raw_location.get("uri")
            uri = raw_uri if isinstance(raw_uri, str) else ""
            resolved = resolve_location(uri, raw_location.get("range"), ctx)
        else:
            resolved = resolve_location("", None, ctx)
        entry = {
            "name": _scrub_str(ctx, item.get("name")),
            "kind": _int_or_none(item.get("kind")),
            "tags": _int_list(item.get("tags")),
            "deprecated": bool(item.get("deprecated", False)),
            "container_name": _scrub_optional(ctx, item.get("containerName")),
            "location": resolved,
        }
        entry.update(_symbol_location_fields(resolved))
        return entry
    children: list[dict[str, Any]] = []
    raw_children = item.get("children")
    if isinstance(raw_children, (list, tuple)):
        for child in raw_children:
            normalized_child = _normalize_document_symbol(child, ctx)
            if normalized_child is not None:
                children.append(normalized_child)
    return {
        "name": _scrub_str(ctx, item.get("name")),
        "detail": _scrub_optional(ctx, item.get("detail")),
        "kind": _int_or_none(item.get("kind")),
        "tags": _int_list(item.get("tags")),
        "deprecated": bool(item.get("deprecated", False)),
        "range": _flat_range(item.get("range")),
        "selection_range": _flat_range(item.get("selectionRange")),
        "children": children,
    }


def normalize_document_symbols(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    symbols: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_document_symbol(item, ctx)
        if normalized is not None:
            symbols.append(normalized)
    return {"kind": "document_symbols", "symbols": symbols}


def _normalize_workspace_symbol(
    item: Any, ctx: NormalizeContext
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    raw_location = item.get("location")
    if isinstance(raw_location, dict):
        raw_uri = raw_location.get("uri")
        uri = raw_uri if isinstance(raw_uri, str) else ""
        resolved = resolve_location(uri, raw_location.get("range"), ctx)
    else:
        resolved = resolve_location("", None, ctx)
    entry = {
        "name": _scrub_str(ctx, item.get("name")),
        "kind": _int_or_none(item.get("kind")),
        "container_name": _scrub_optional(ctx, item.get("containerName")),
        "tags": _int_list(item.get("tags")),
        "deprecated": bool(item.get("deprecated", False)),
        "location": resolved,
    }
    entry.update(_symbol_location_fields(resolved))
    entry["data"] = (
        _scrub_value(ctx, item.get("data")) if "data" in item else None
    )
    return entry


def normalize_workspace_symbols(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    symbols: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_workspace_symbol(item, ctx)
        if normalized is not None:
            symbols.append(normalized)
    return {"kind": "workspace_symbols", "symbols": symbols}


# -- completion and signature help ---------------------------------------


def _normalize_command(command: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(command, dict):
        return None
    arguments = command.get("arguments")
    return {
        "title": _scrub_str(ctx, command.get("title")),
        "command": _scrub_str(ctx, command.get("command")),
        "arguments": _scrub_value(ctx, arguments) if arguments is not None else [],
    }


def _completion_text_edit(edit: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(edit, dict):
        return None
    if "range" in edit:
        previews = normalize_edit(edit, ctx)
        return previews[0] if previews else None
    new_text = edit.get("newText")
    return {
        "new_text": "" if new_text is None else str(new_text),
        "insert": _flat_range(edit.get("insert"))
        if isinstance(edit.get("insert"), dict)
        else None,
        "replace": _flat_range(edit.get("replace"))
        if isinstance(edit.get("replace"), dict)
        else None,
    }


def _normalize_completion_item(
    item: Any, ctx: NormalizeContext
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    additional = item.get("additionalTextEdits")
    return {
        "label": _scrub_str(ctx, item.get("label")),
        "kind": _int_or_none(item.get("kind")),
        "detail": _scrub_optional(ctx, item.get("detail")),
        "documentation": _scrub_optional(ctx, _text_content(item.get("documentation"))),
        "deprecated": bool(item.get("deprecated", False)),
        "preselect": bool(item.get("preselect", False)),
        "tags": _int_list(item.get("tags")),
        "sort_text": _scrub_optional(ctx, item.get("sortText")),
        "filter_text": _scrub_optional(ctx, item.get("filterText")),
        "insert_text": _scrub_optional(ctx, item.get("insertText")),
        "insert_text_format": _int_or_none(item.get("insertTextFormat")),
        "text_edit": _completion_text_edit(item.get("textEdit"), ctx),
        "additional_text_edits": normalize_edit(additional, ctx)
        if isinstance(additional, (list, tuple))
        else [],
        "command": _normalize_command(item.get("command"), ctx),
        "data": _scrub_value(ctx, item.get("data")) if "data" in item else None,
    }


def normalize_completion(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    is_incomplete = False
    raw_items: list[Any] = []
    if isinstance(result, dict):
        is_incomplete = bool(result.get("isIncomplete", False))
        items = result.get("items")
        if isinstance(items, (list, tuple)):
            raw_items = list(items)
    elif isinstance(result, (list, tuple)):
        raw_items = list(result)
    items: list[dict[str, Any]] = []
    for item in raw_items:
        normalized = _normalize_completion_item(item, ctx)
        if normalized is not None:
            items.append(normalized)
    return {
        "kind": "completion",
        "is_incomplete": is_incomplete,
        "items": items,
    }


def _normalize_parameter(param: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(param, dict):
        return None
    label = param.get("label")
    if isinstance(label, (list, tuple)) and len(label) == 2:
        label_value: Any = [_int_value(label[0], 0), _int_value(label[1], 0)]
    elif label is not None:
        label_value = _scrub_str(ctx, label)
    else:
        label_value = None
    return {
        "label": label_value,
        "documentation": _scrub_optional(ctx, _text_content(param.get("documentation"))),
    }


def _normalize_signature(sig: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(sig, dict):
        return None
    parameters: list[dict[str, Any]] = []
    raw_parameters = sig.get("parameters")
    if isinstance(raw_parameters, (list, tuple)):
        for param in raw_parameters:
            normalized_param = _normalize_parameter(param, ctx)
            if normalized_param is not None:
                parameters.append(normalized_param)
    return {
        "label": _scrub_str(ctx, sig.get("label")),
        "documentation": _scrub_optional(ctx, _text_content(sig.get("documentation"))),
        "parameters": parameters,
        "active_parameter": _int_or_none(sig.get("activeParameter")),
    }


def normalize_signature_help(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    signatures: list[dict[str, Any]] = []
    active_signature: int | None = None
    active_parameter: int | None = None
    if isinstance(result, dict):
        raw_signatures = result.get("signatures")
        if isinstance(raw_signatures, (list, tuple)):
            for signature in raw_signatures:
                normalized = _normalize_signature(signature, ctx)
                if normalized is not None:
                    signatures.append(normalized)
        active_signature = _int_or_none(result.get("activeSignature"))
        active_parameter = _int_or_none(result.get("activeParameter"))
    return {
        "kind": "signature_help",
        "signatures": signatures,
        "active_signature": active_signature,
        "active_parameter": active_parameter,
    }


# -- code actions --------------------------------------------------------


def _normalize_action(action: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(action, dict):
        return None
    title = _scrub_str(ctx, action.get("title"))
    raw_edit = action.get("edit")
    edit_preview = normalize_edit(raw_edit, ctx) if isinstance(raw_edit, dict) else []
    raw_diagnostics = action.get("diagnostics")
    diagnostics = (
        normalize_diagnostics(raw_diagnostics, ctx)
        if isinstance(raw_diagnostics, (list, tuple))
        else []
    )
    raw_disabled = action.get("disabled")
    disabled = None
    if isinstance(raw_disabled, dict):
        disabled = {"reason": _scrub_optional(ctx, raw_disabled.get("reason"))}
    raw_command = action.get("command")
    if isinstance(raw_command, str):
        command = {
            "title": title,
            "command": _scrub_str(ctx, raw_command),
            "arguments": _scrub_value(ctx, action.get("arguments"))
            if action.get("arguments") is not None
            else [],
        }
    else:
        command = _normalize_command(raw_command, ctx)
    return {
        "title": title,
        "kind": _scrub_optional(ctx, action.get("kind")),
        "preferred": bool(action.get("isPreferred", False)),
        "diagnostics": diagnostics,
        "edit_preview": edit_preview,
        "command": command,
        "disabled": disabled,
        "data": _scrub_value(ctx, action.get("data")) if "data" in action else None,
    }


def normalize_code_actions(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_action(item, ctx)
        if normalized is not None:
            actions.append(normalized)
    return {"kind": "code_actions", "actions": actions}


# -- code lenses, inlay hints, document links ----------------------------


def _normalize_code_lens_item(item: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    command = _normalize_command(item.get("command"), ctx)
    return {
        "range": _flat_range(item.get("range")),
        "title": command["title"] if command is not None else None,
        "command": command,
        "data": _scrub_value(ctx, item.get("data")) if "data" in item else None,
    }


def normalize_code_lens(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    lenses: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_code_lens_item(item, ctx)
        if normalized is not None:
            lenses.append(normalized)
    return {"kind": "code_lenses", "lenses": lenses}


def _normalize_inlay_hint_item(item: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    position = item.get("position")
    line = _coord(position.get("line")) if isinstance(position, dict) else 0
    character = _coord(position.get("character")) if isinstance(position, dict) else 0
    raw_label = item.get("label")
    if isinstance(raw_label, (list, tuple)):
        parts: list[str] = []
        for part in raw_label:
            if isinstance(part, dict):
                value = part.get("value")
                parts.append("" if value is None else str(value))
            elif part is not None:
                parts.append(str(part))
        label = _scrub_str(ctx, "".join(parts))
    else:
        label = _scrub_str(ctx, raw_label)
    text_edits: list[dict[str, Any]] = []
    raw_text_edits = item.get("textEdits")
    if isinstance(raw_text_edits, (list, tuple)):
        text_edits = normalize_edit(list(raw_text_edits), ctx)
    return {
        "line": line,
        "character": character,
        "label": label,
        "kind": _int_or_none(item.get("kind")),
        "tooltip": _scrub_optional(ctx, _text_content(item.get("tooltip"))),
        "padding_left": bool(item.get("paddingLeft")) if "paddingLeft" in item else None,
        "padding_right": bool(item.get("paddingRight")) if "paddingRight" in item else None,
        "text_edits": text_edits,
        "data": _scrub_value(ctx, item.get("data")) if "data" in item else None,
    }


def normalize_inlay_hints(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    hints: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_inlay_hint_item(item, ctx)
        if normalized is not None:
            hints.append(normalized)
    return {"kind": "inlay_hints", "hints": hints}


def _normalize_document_link_item(
    item: Any, ctx: NormalizeContext
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    raw_target = item.get("target")
    target = raw_target if isinstance(raw_target, str) else None
    raw_path, path_obj = _uri_to_path(target)
    workspace_path = _workspace_path(raw_path, path_obj, ctx)
    return {
        "range": _flat_range(item.get("range")),
        "target": _scrub_optional(ctx, target),
        "path": raw_path,
        "workspace_path": workspace_path,
        "in_workspace": workspace_path is not None,
        "tooltip": _scrub_optional(ctx, item.get("tooltip")),
        "data": _scrub_value(ctx, item.get("data")) if "data" in item else None,
    }


def normalize_document_links(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    links: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_document_link_item(item, ctx)
        if normalized is not None:
            links.append(normalized)
    return {"kind": "document_links", "links": links}


# -- colors, folding, selection ------------------------------------------


def _normalize_color_item(item: Any, ctx: NormalizeContext) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    color = item.get("color")
    if not isinstance(color, dict):
        color = {}
    entry: dict[str, Any] = _flat_range(item.get("range"))
    entry["red"] = _number(color.get("red"), 0.0)
    entry["green"] = _number(color.get("green"), 0.0)
    entry["blue"] = _number(color.get("blue"), 0.0)
    entry["alpha"] = _number(color.get("alpha"), 1.0)
    return entry


def normalize_document_colors(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    colors: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_color_item(item, ctx)
        if normalized is not None:
            colors.append(normalized)
    return {"kind": "document_colors", "colors": colors}


def _normalize_folding_range(
    item: Any, ctx: NormalizeContext
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    return {
        "start_line": _int_value(item.get("startLine"), 0),
        "start_character": _int_or_none(item.get("startCharacter")),
        "end_line": _int_value(item.get("endLine"), 0),
        "end_character": _int_or_none(item.get("endCharacter")),
        "kind": _scrub_optional(ctx, item.get("kind")),
        "collapsed_text": _scrub_optional(ctx, item.get("collapsedText")),
    }


def normalize_folding_ranges(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    ranges: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_folding_range(item, ctx)
        if normalized is not None:
            ranges.append(normalized)
    return {"kind": "folding_ranges", "ranges": ranges}


def _normalize_selection_range(
    item: Any, ctx: NormalizeContext, depth: int = 0
) -> dict[str, Any] | None:
    if not isinstance(item, dict) or depth > 1000:
        return None
    entry: dict[str, Any] = _flat_range(item.get("range"))
    parent = item.get("parent")
    entry["parent"] = (
        _normalize_selection_range(parent, ctx, depth + 1)
        if isinstance(parent, dict)
        else None
    )
    return entry


def normalize_selection_ranges(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    ranges: list[dict[str, Any]] = []
    for item in _as_list(result):
        normalized = _normalize_selection_range(item, ctx)
        if normalized is not None:
            ranges.append(normalized)
    return {"kind": "selection_ranges", "ranges": ranges}


# -- semantic tokens -----------------------------------------------------


def _legend_names(legend: Any, camel_key: str, snake_key: str) -> list[str]:
    if not isinstance(legend, dict):
        return []
    value = legend.get(camel_key)
    if value is None:
        value = legend.get(snake_key)
    if not isinstance(value, (list, tuple)):
        return []
    return [item if isinstance(item, str) else str(item) for item in value]


def decode_semantic_tokens(
    data: list[int], legend: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Decode LSP relative semantic token data with the server's legend."""
    if not isinstance(data, (list, tuple)):
        return []
    token_types = _legend_names(legend, "tokenTypes", "token_types")
    token_modifiers = _legend_names(legend, "tokenModifiers", "token_modifiers")
    tokens: list[dict[str, Any]] = []
    line = 0
    character = 0
    usable = len(data) - (len(data) % 5)
    for index in range(0, usable, 5):
        try:
            delta_line = int(data[index])
            delta_start = int(data[index + 1])
            length = int(data[index + 2])
            token_type = int(data[index + 3])
            token_modifiers_mask = int(data[index + 4])
        except (TypeError, ValueError):
            continue
        if (
            delta_line < 0
            or delta_start < 0
            or length < 0
            or token_type < 0
            or token_modifiers_mask < 0
        ):
            continue
        if delta_line > 0:
            line += delta_line
            character = delta_start
        else:
            character += delta_start
        type_name = (
            token_types[token_type]
            if token_type < len(token_types)
            else str(token_type)
        )
        modifier_names: list[str] = []
        bit = 0
        mask = token_modifiers_mask
        while mask:
            if mask & 1:
                modifier_names.append(
                    token_modifiers[bit]
                    if bit < len(token_modifiers)
                    else str(bit)
                )
            mask >>= 1
            bit += 1
        tokens.append(
            {
                "line": line,
                "character": character,
                "length": length,
                "type": token_type,
                "modifiers": token_modifiers_mask,
                "type_name": type_name,
                "modifier_names": modifier_names,
            }
        )
    return tokens


def normalize_semantic_tokens(
    result: Any, ctx: NormalizeContext, legend: dict[str, Any] | None = None
) -> dict[str, Any]:
    data: list[int] = []
    result_id: str | None = None
    if isinstance(result, dict):
        raw_data = result.get("data")
        if isinstance(raw_data, (list, tuple)):
            data = list(raw_data)
        result_id = _scrub_optional(ctx, result.get("resultId"))
    elif isinstance(result, (list, tuple)):
        data = list(result)
    return {
        "kind": "semantic_tokens",
        "tokens": decode_semantic_tokens(data, legend),
        "result_id": result_id,
    }


# -- diagnostics ---------------------------------------------------------


def _normalize_code(value: Any, ctx: NormalizeContext) -> int | str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return _scrub_str(ctx, value)


def _normalize_related_information(
    info: Any, ctx: NormalizeContext
) -> dict[str, Any] | None:
    if not isinstance(info, dict):
        return None
    location = info.get("location")
    if not isinstance(location, dict):
        return None
    raw_uri = location.get("uri")
    uri = _scrub_str(ctx, raw_uri) if raw_uri is not None else ""
    return {
        "location": {
            "uri": uri,
            "range": _canonical_range(location.get("range")),
        },
        "message": _scrub_str(ctx, info.get("message")),
    }


def _normalize_diagnostic(
    item: Any, ctx: NormalizeContext
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    raw_description = item.get("codeDescription")
    code_description = None
    if isinstance(raw_description, dict) and raw_description.get("href") is not None:
        code_description = {"href": _scrub_str(ctx, raw_description.get("href"))}
    raw_related = item.get("relatedInformation")
    related_information: list[dict[str, Any]] | None = None
    if isinstance(raw_related, (list, tuple)):
        related_information = []
        for entry in raw_related:
            normalized = _normalize_related_information(entry, ctx)
            if normalized is not None:
                related_information.append(normalized)
    raw_tags = item.get("tags")
    tags = _int_list(raw_tags) if isinstance(raw_tags, (list, tuple)) else None
    return {
        "range": _canonical_range(item.get("range")),
        "severity": _int_or_none(item.get("severity")),
        "code": _normalize_code(item.get("code"), ctx),
        "source": _scrub_optional(ctx, item.get("source")),
        "codeDescription": code_description,
        "message": _scrub_str(ctx, item.get("message")),
        "tags": tags,
        "relatedInformation": related_information,
        "data": _scrub_value(ctx, item.get("data")) if "data" in item else None,
    }


def _diagnostic_sort_key(diagnostic: dict[str, Any]) -> tuple[Any, ...]:
    range_value = diagnostic["range"]
    start = range_value["start"]
    end = range_value["end"]
    severity = diagnostic.get("severity")
    severity_key = severity if isinstance(severity, int) else 0
    return (
        start["line"],
        start["character"],
        end["line"],
        end["character"],
        severity_key,
        diagnostic.get("source") or "",
        diagnostic.get("message") or "",
    )


def normalize_diagnostics(
    items: list[dict], ctx: NormalizeContext
) -> list[dict]:
    if isinstance(items, dict):
        raw_items = items.get("items")
        items = raw_items if isinstance(raw_items, (list, tuple)) else []
    if not isinstance(items, (list, tuple)):
        return []
    diagnostics: list[dict[str, Any]] = []
    for item in items:
        normalized = _normalize_diagnostic(item, ctx)
        if normalized is not None:
            diagnostics.append(normalized)
    diagnostics.sort(key=_diagnostic_sort_key)
    return diagnostics


def normalize_diagnostic_report(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    items: list[Any] = []
    result_id: str | None = None
    report_kind: str | None = None
    if isinstance(result, dict):
        report_kind = _scrub_optional(ctx, result.get("kind"))
        result_id = _scrub_optional(ctx, result.get("resultId"))
        raw_items = result.get("items")
        if isinstance(raw_items, (list, tuple)):
            items = list(raw_items)
    elif isinstance(result, (list, tuple)):
        items = list(result)
    return {
        "kind": "diagnostics",
        "diagnostics": normalize_diagnostics(items, ctx),
        "result_id": result_id,
        "report_kind": report_kind,
    }


# -- rename, linked editing, resolve results -----------------------------


def normalize_prepare_rename(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    if result is None:
        return {
            "kind": "prepare_rename",
            "available": False,
            "default_behavior": False,
            "range": None,
            "placeholder": None,
        }
    if isinstance(result, dict) and result.get("defaultBehavior") is True:
        return {
            "kind": "prepare_rename",
            "available": True,
            "default_behavior": True,
            "range": None,
            "placeholder": None,
        }
    range_obj: Any = None
    placeholder: Any = None
    if isinstance(result, dict):
        if isinstance(result.get("range"), dict):
            range_obj = result.get("range")
        elif "start" in result and "end" in result:
            range_obj = result
        placeholder = result.get("placeholder")
    return {
        "kind": "prepare_rename",
        "available": range_obj is not None,
        "default_behavior": False,
        "range": _flat_range(range_obj) if isinstance(range_obj, dict) else None,
        "placeholder": _scrub_optional(ctx, placeholder),
    }


def normalize_linked_editing(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    ranges: list[dict[str, int]] = []
    word_pattern: str | None = None
    if isinstance(result, dict):
        raw_ranges = result.get("ranges")
        if isinstance(raw_ranges, (list, tuple)):
            for item in raw_ranges:
                if isinstance(item, dict):
                    ranges.append(_flat_range(item))
        word_pattern = _scrub_optional(ctx, result.get("wordPattern"))
    return {
        "kind": "linked_editing",
        "ranges": ranges,
        "word_pattern": word_pattern,
    }


def _normalize_code_lens_resolve(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    item = _first_dict(result)
    lens = _normalize_code_lens_item(item, ctx) if item is not None else None
    return {"kind": "code_lens", "lens": lens}


def _normalize_inlay_hint_resolve(result: Any, ctx: NormalizeContext) -> dict[str, Any]:
    item = _first_dict(result)
    hint = _normalize_inlay_hint_item(item, ctx) if item is not None else None
    return {"kind": "inlay_hint", "hint": hint}


def _normalize_document_link_resolve(
    result: Any, ctx: NormalizeContext
) -> dict[str, Any]:
    item = _first_dict(result)
    link = _normalize_document_link_item(item, ctx) if item is not None else None
    return {"kind": "document_link", "link": link}


# -- dispatch ------------------------------------------------------------

_LOCATION_METHODS = frozenset(
    {
        "textDocument/definition",
        "textDocument/declaration",
        "textDocument/typeDefinition",
        "textDocument/implementation",
        "textDocument/references",
        "textDocument/documentHighlight",
    }
)
_EDIT_METHODS = frozenset(
    {
        "textDocument/formatting",
        "textDocument/rangeFormatting",
        "textDocument/rename",
    }
)


def normalize_result(
    method: str,
    result: Any,
    ctx: NormalizeContext,
    legend: dict[str, Any] | None = None,
    *,
    document_uri: str | None = None,
) -> Any:
    """Dispatch normalization for one LSP method result."""
    if method == "textDocument/hover":
        return normalize_hover(result, ctx)
    if method in _LOCATION_METHODS:
        return normalize_locations(method, result, ctx)
    if method == "textDocument/completion":
        return normalize_completion(result, ctx)
    if method == "textDocument/signatureHelp":
        return normalize_signature_help(result, ctx)
    if method == "textDocument/prepareRename":
        return normalize_prepare_rename(result, ctx)
    if method == "textDocument/linkedEditingRange":
        return normalize_linked_editing(result, ctx)
    if method == "textDocument/codeAction":
        return normalize_code_actions(result, ctx)
    if method in _EDIT_METHODS:
        return normalize_edits(method, result, ctx, document_uri=document_uri)
    if method == "textDocument/documentSymbol":
        return normalize_document_symbols(result, ctx)
    if method == "textDocument/diagnostic":
        return normalize_diagnostic_report(result, ctx)
    if method == "textDocument/semanticTokens/full":
        return normalize_semantic_tokens(result, ctx, legend)
    if method == "textDocument/foldingRange":
        return normalize_folding_ranges(result, ctx)
    if method == "textDocument/codeLens":
        return normalize_code_lens(result, ctx)
    if method == "textDocument/documentLink":
        return normalize_document_links(result, ctx)
    if method == "textDocument/inlayHint":
        return normalize_inlay_hints(result, ctx)
    if method == "textDocument/documentColor":
        return normalize_document_colors(result, ctx)
    if method == "textDocument/selectionRange":
        return normalize_selection_ranges(result, ctx)
    if method == "workspace/symbol":
        return normalize_workspace_symbols(result, ctx)
    if method == "codeLens/resolve":
        return _normalize_code_lens_resolve(result, ctx)
    if method == "inlayHint/resolve":
        return _normalize_inlay_hint_resolve(result, ctx)
    if method == "documentLink/resolve":
        return _normalize_document_link_resolve(result, ctx)
    return {
        "kind": "unknown",
        "method": _scrub_str(ctx, method),
        "value": _scrub_value(ctx, result),
    }
