"""Scrub workspace-root absolute paths from server-derived strings and data."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_PATH_CHARS = r"A-Za-z0-9_.\-/"


class WorkspaceScrubber:
    """Replace occurrences of a workspace root path (and its file:// URI) with relative paths."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._pattern: re.Pattern[str] | None = None
        self._variants: dict[str, tuple[str, bool]] = {}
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

        entries: list[tuple[str, str, bool]] = []
        for form in forms:
            separator = "/" if form.startswith("file:") else os.sep
            entries.append((form + separator, form, True))
            entries.append((form, form, False))
        entries.sort(key=lambda entry: len(entry[0]), reverse=True)

        alternatives: list[str] = []
        for index, (pattern_text, base, has_sep) in enumerate(entries):
            group = f"v{index}"
            escaped = re.escape(pattern_text)
            if has_sep:
                alternatives.append(f"(?P<{group}>{escaped})")
            else:
                alternatives.append(f"(?P<{group}>{escaped}(?![{_PATH_CHARS}]))")
            self._variants[group] = (base, has_sep)
        self._pattern = re.compile(
            f"(?<![{_PATH_CHARS}])(?:" + "|".join(alternatives) + ")"
        )

    def scrub_text(self, text: str) -> str:
        if self._pattern is None:
            return text

        def replace(match: re.Match[str]) -> str:
            for group, value in match.groupdict().items():
                if value is not None:
                    _base, has_sep = self._variants[group]
                    if has_sep:
                        at_end = match.end() == len(text)
                        if at_end or text[match.end()].isspace():
                            return "."
                        return ""
                    return "."
            return match.group(0)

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
