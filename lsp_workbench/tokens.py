"""Regex atom scan yielding word and number probe positions."""

from __future__ import annotations

import re
from dataclasses import dataclass

from lsp_workbench.text import LineIndex

_WORD_RE = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True)
class Atom:
    """A word or number token with Python offsets and UTF-16 LSP positions."""

    index: int
    text: str
    start: int
    end: int
    kind: str
    line: int
    character: int
    end_line: int
    end_character: int


def scan_atoms(text: str, index: LineIndex | None = None) -> list[Atom]:
    """Scan ``text`` for word/number atoms, skipping punctuation and whitespace."""
    line_index = index or LineIndex.from_text(text)
    atoms: list[Atom] = []
    for match in _WORD_RE.finditer(text):
        start, end = match.span()
        token = match.group(0)
        kind = "number" if token.isdigit() else "word"
        start_pos = line_index.offset_to_position(start)
        end_pos = line_index.offset_to_position(end)
        atoms.append(
            Atom(
                index=len(atoms),
                text=token,
                start=start,
                end=end,
                kind=kind,
                line=start_pos.line,
                character=start_pos.character,
                end_line=end_pos.line,
                end_character=end_pos.character,
            )
        )
    return atoms
