"""UTF-16 line index for converting between string offsets and LSP positions."""

from __future__ import annotations

from bisect import bisect_right

from lsprotocol.types import Position, Range


def _utf16_len(text: str) -> int:
    return sum(len(ch.encode("utf-16-le")) // 2 for ch in text)


def split_lines_content(text: str) -> list[str]:
    """Return the content of each line, splitting on ``\\n`` and trimming ``\\r``."""
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


class LineIndex:
    """Precomputed line metadata for an immutable document string."""

    def __init__(
        self,
        text: str,
        line_starts: list[int],
        content_ends: list[int],
        lines: list[str],
        utf16_lengths: list[int],
    ) -> None:
        self._text = text
        self._line_starts = line_starts
        self._content_ends = content_ends
        self._lines = lines
        self._utf16_lengths = utf16_lengths

    @classmethod
    def from_text(cls, text: str) -> LineIndex:
        raw_lines = text.split("\n")
        lines = split_lines_content(text)
        line_starts: list[int] = []
        content_ends: list[int] = []
        utf16_lengths: list[int] = []
        offset = 0
        for raw, line in zip(raw_lines, lines):
            line_starts.append(offset)
            content_ends.append(offset + len(line))
            utf16_lengths.append(_utf16_len(line))
            offset += len(raw) + 1
        return cls(text, line_starts, content_ends, lines, utf16_lengths)

    @property
    def line_count(self) -> int:
        return len(self._lines)

    def line_text(self, line: int) -> str:
        return self._lines[line]

    def line_offset(self, line: int) -> int:
        return self._line_starts[line]

    def offset_to_position(self, offset: int) -> Position:
        offset = max(0, min(offset, len(self._text)))
        line = max(0, bisect_right(self._line_starts, offset) - 1)
        line_start = self._line_starts[line]
        character = _utf16_len(self._text[line_start:offset])
        return Position(line, character)

    def position_to_offset(self, position: Position) -> int:
        line = max(0, position.line)
        if line >= self.line_count:
            return _utf16_len(self._text)
        character = max(0, position.character)
        if character >= self._utf16_lengths[line]:
            return self._content_ends[line]
        line_start = self._line_starts[line]
        units = 0
        for index, ch in enumerate(self._lines[line]):
            width = len(ch.encode("utf-16-le")) // 2
            if units + width > character:
                return line_start + index
            units += width
        return self._content_ends[line]

    def offsets_to_range(self, start: int, end: int) -> Range:
        return Range(self.offset_to_position(start), self.offset_to_position(end))

    def range_offsets(self, r: Range) -> tuple[int, int]:
        return (self.position_to_offset(r.start), self.position_to_offset(r.end))
