"""Scrub workspace-root absolute paths from server-derived strings and data."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_PATH_CHARS = r"A-Za-z0-9_.\-/"


def _starts_relative_path(char: str) -> bool:
    return char.isalnum() or char in "._-/"


class WorkspaceScrubber:
    """Replace occurrences of a workspace root path (and its file:// URI) with relative paths."""

    def __init__(self, root: Path) -> None:
        self._pattern: re.Pattern[str] | None = None
        self._separator_groups: set[str] = set()
        if not root.is_absolute():
            return
        if root.resolve() == Path(root.anchor):
            return

        forms = [str(root)]
        posix = root.as_posix()
        if posix not in forms:
            forms.append(posix)
        try:
            uri = root.as_uri()
        except ValueError:
            uri = ""
        if uri and uri not in forms:
            forms.append(uri)

        entries: list[tuple[str, bool]] = []
        for form in forms:
            separator = "/" if form.startswith("file:") else os.sep
            entries.append((form + separator, True))
            entries.append((form, False))
        entries.sort(key=lambda entry: len(entry[0]), reverse=True)

        alternatives: list[str] = []
        for index, (pattern_text, has_sep) in enumerate(entries):
            group = f"v{index}"
            escaped = re.escape(pattern_text)
            if has_sep:
                alternatives.append(f"(?P<{group}>{escaped})")
                self._separator_groups.add(group)
            else:
                alternatives.append(f"(?P<{group}>{escaped}(?![{_PATH_CHARS}]))")
        self._pattern = re.compile(
            f"(?<![{_PATH_CHARS}])(?:" + "|".join(alternatives) + ")"
        )

    def scrub_text(self, text: str) -> str:
        if self._pattern is None:
            return text

        def replace(match: re.Match[str]) -> str:
            group = match.lastgroup
            if group in self._separator_groups:
                if match.end() == len(text) or not _starts_relative_path(
                    text[match.end()]
                ):
                    return "."
                return ""
            return "."

        return self._pattern.sub(replace, text)

    def scrub(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.scrub_text(value)
        if isinstance(value, Mapping):
            return {
                self.scrub(key): self.scrub(item) for key, item in value.items()
            }
        if isinstance(value, list):
            return [self.scrub(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.scrub(item) for item in value)
        return value
