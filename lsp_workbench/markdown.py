"""Safe Markdown-to-HTML renderer for hover and diagnostic Markdown.

Only a small, fixed subset of Markdown is supported, and every piece of text
is HTML-escaped before it is emitted. The renderer never passes raw HTML
through, never emits image tags, and only turns ``http://`` / ``https://``
links into anchors.
"""

from __future__ import annotations

import html
import re

_UNORDERED_LIST_RE = re.compile(r"^([ \t]*)([-*+])\s+(.*)$")
_ORDERED_LIST_RE = re.compile(r"^([ \t]*)(\d+)[.)]\s+(.*)$")
_HEADING_RE = re.compile(r"^[ \t]{0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$")
_BLOCKQUOTE_RE = re.compile(r"^[ \t]{0,3}>[ \t]?(.*)$")
_LANGUAGE_RE = re.compile(r"^[A-Za-z0-9_+#.-]+$")
_URL_RE = re.compile(r"https?://[^\s\x00-\x1f\x7f\"'<>`\\]+\Z", re.IGNORECASE)


def escape_html(text: str) -> str:
    """Escape text for use in HTML text or a quoted attribute value."""
    return html.escape(text, quote=True)


def _indent_width(whitespace: str) -> int:
    return len(whitespace.expandtabs(4))


def _match_list_item(line: str) -> tuple[int, bool, str] | None:
    match = _UNORDERED_LIST_RE.match(line)
    if match is not None:
        return _indent_width(match.group(1)), False, match.group(3)
    match = _ORDERED_LIST_RE.match(line)
    if match is not None:
        return _indent_width(match.group(1)), True, match.group(3)
    return None


def _starts_block(line: str) -> bool:
    return bool(
        _FENCE_OPEN_RE.match(line)
        or _HEADING_RE.match(line)
        or _BLOCKQUOTE_RE.match(line)
        or _match_list_item(line) is not None
    )


def _is_allowed_url(url: str) -> bool:
    if not _URL_RE.fullmatch(url):
        return False
    # Reject schemes with leading whitespace or control characters outright.
    return url.lower().startswith(("http://", "https://"))


def _parse_link(text: str, start: int) -> tuple[str, str, int] | None:
    """Parse ``[label](url)`` starting at ``start`` (which must be ``[``)."""
    depth = 1
    close_label = start + 1
    while close_label < len(text):
        char = text[close_label]
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                break
        close_label += 1
    if depth != 0:
        return None
    if close_label + 1 >= len(text) or text[close_label + 1] != "(":
        return None

    paren_depth = 1
    cursor = close_label + 2
    while cursor < len(text):
        char = text[cursor]
        if char == "(":
            paren_depth += 1
        elif char == ")":
            paren_depth -= 1
            if paren_depth == 0:
                label = text[start + 1 : close_label]
                url = text[close_label + 2 : cursor]
                return label, url, cursor + 1
        cursor += 1
    return None


def _render_inline(text: str, depth: int = 0) -> str:
    if depth > 20:
        return escape_html(text)
    out: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        char = text[i]

        if char == "`":
            run_end = i
            while run_end < length and text[run_end] == "`":
                run_end += 1
            ticks = text[i:run_end]
            close = text.find(ticks, run_end)
            if close != -1:
                out.append("<code>" + escape_html(text[run_end:close]) + "</code>")
                i = close + len(ticks)
            else:
                out.append(ticks)
                i = run_end
            continue

        if char == "!" and i + 1 < length and text[i + 1] == "[":
            parsed = _parse_link(text, i + 1)
            if parsed is not None:
                label, _url, end = parsed
                out.append(escape_html(label))
                i = end
                continue

        if char == "[":
            parsed = _parse_link(text, i)
            if parsed is not None:
                label, url, end = parsed
                if _is_allowed_url(url):
                    out.append(
                        '<a href="'
                        + escape_html(url)
                        + '" rel="noopener">'
                        + _render_inline(label, depth + 1)
                        + "</a>"
                    )
                else:
                    out.append(_render_inline(label, depth + 1))
                i = end
                continue

        if char == "*":
            if i + 1 < length and text[i + 1] == "*":
                close = text.find("**", i + 2)
                if close != -1 and close > i + 2:
                    out.append(
                        "<strong>"
                        + _render_inline(text[i + 2 : close], depth + 1)
                        + "</strong>"
                    )
                    i = close + 2
                    continue
                out.append("**")
                i += 2
                continue
            close = text.find("*", i + 1)
            if close != -1 and close > i + 1:
                out.append(
                    "<em>" + _render_inline(text[i + 1 : close], depth + 1) + "</em>"
                )
                i = close + 1
                continue
            out.append("*")
            i += 1
            continue

        out.append(escape_html(char))
        i += 1
    return "".join(out)


def _consume_list(
    lines: list[str], start: int, base_indent: int, depth: int = 0
) -> tuple[str, int]:
    first = _match_list_item(lines[start])
    assert first is not None
    ordered = first[1]
    tag = "ol" if ordered else "ul"
    out = [f"<{tag}>"]
    i = start
    total = len(lines)
    while i < total:
        item = _match_list_item(lines[i])
        if item is None:
            break
        indent, item_ordered, content = item
        if indent != base_indent or item_ordered != ordered:
            break
        i += 1
        children: list[str] = []
        while i < total:
            nested = _match_list_item(lines[i])
            if nested is None or nested[0] <= base_indent:
                break
            child_html, i = _consume_list(lines, i, nested[0], depth + 1)
            children.append(child_html)
        out.append(
            "<li>"
            + _render_inline(content, depth)
            + "".join(children)
            + "</li>"
        )
    out.append(f"</{tag}>")
    return "".join(out), i


def _render_blocks(lines: list[str], depth: int = 0) -> str:
    if depth > 20:
        return "<p>" + escape_html("\n".join(lines)) + "</p>"
    parts: list[str] = []
    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        fence = _FENCE_OPEN_RE.match(line)
        if fence is not None:
            fence_seq = fence.group(1)
            fence_char = fence_seq[0]
            fence_len = len(fence_seq)
            info = fence.group(2).strip()
            close_re = re.compile(
                r"^[ \t]{0,3}"
                + re.escape(fence_char)
                + "{"
                + str(fence_len)
                + r",}[ \t]*$"
            )
            i += 1
            code_lines: list[str] = []
            while i < total and not close_re.match(lines[i]):
                code_lines.append(lines[i])
                i += 1
            if i < total:
                i += 1  # consume closing fence
            language = info.split()[0] if info else ""
            if language and _LANGUAGE_RE.fullmatch(language):
                opener = f'<pre><code class="language-{escape_html(language)}">'
            else:
                opener = "<pre><code>"
            parts.append(opener + escape_html("\n".join(code_lines)) + "</code></pre>")
            continue

        heading = _HEADING_RE.match(line)
        if heading is not None:
            level = len(heading.group(1))
            content = (heading.group(2) or "").strip()
            content = re.sub(r"[ \t]+#+$", "", content).strip()
            parts.append(
                f"<h{level}>{_render_inline(content, depth)}</h{level}>"
            )
            i += 1
            continue

        quote = _BLOCKQUOTE_RE.match(line)
        if quote is not None:
            inner_lines: list[str] = []
            while i < total:
                matched = _BLOCKQUOTE_RE.match(lines[i])
                if matched is None:
                    break
                inner_lines.append(matched.group(1))
                i += 1
            parts.append(
                "<blockquote>"
                + _render_blocks(inner_lines, depth + 1)
                + "</blockquote>"
            )
            continue

        item = _match_list_item(line)
        if item is not None:
            list_html, i = _consume_list(lines, i, item[0], depth)
            parts.append(list_html)
            continue

        paragraph_lines: list[str] = []
        while i < total and lines[i].strip():
            if paragraph_lines and _starts_block(lines[i]):
                break
            paragraph_lines.append(lines[i].strip())
            i += 1
        parts.append(
            "<p>" + _render_inline("\n".join(paragraph_lines), depth) + "</p>"
        )
    return "".join(parts)


def render_markdown(text: str | None) -> str:
    """Render a Markdown subset to safe HTML.

    ``None`` and blank input render as an empty string.
    """
    if text is None:
        return ""
    lines = text.splitlines()
    return _render_blocks(lines)
