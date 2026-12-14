"""Server presets, TOML configuration loading, and server resolution."""

from __future__ import annotations

import copy
import os
import shlex
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping


class ConfigError(Exception):
    """Raised when configuration is missing, malformed, or inconsistent."""


@dataclass(frozen=True)
class ServerPreset:
    """A configured language server preset."""

    name: str
    command: tuple[str, ...]
    language_id: str
    extensions: tuple[str, ...] = ()
    root_markers: tuple[str, ...] = ()
    initialization_options: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)


_JMLTK_DEFAULT_COMMAND = ("jmltk-lsp", "--stdio")

BUILTIN_SERVERS: dict[str, ServerPreset] = {
    "jmltk": ServerPreset(
        name="jmltk",
        command=_JMLTK_DEFAULT_COMMAND,
        language_id="java",
        extensions=(".java", ".jml"),
        root_markers=("jmlproject.json", ".git"),
    ),
}

_SERVER_KEYS = frozenset(
    {
        "command",
        "language_id",
        "extensions",
        "root_markers",
        "initialization_options",
        "settings",
    }
)


def _string_tuple(value: Any, label: str, *, allow_empty: bool = True) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{label} must be a list of strings")
    if not allow_empty and not value:
        raise ConfigError(f"{label} must not be empty")
    if not allow_empty and any(not item for item in value):
        raise ConfigError(f"{label} entries must not be empty")
    return tuple(copy.deepcopy(value))


def _dict_value(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{label} must be a table")
    return copy.deepcopy(value)


def _parse_server(name: str, raw: Any) -> ServerPreset:
    if not isinstance(raw, dict):
        raise ConfigError(f"server {name!r} must be a table")
    unknown = set(raw) - _SERVER_KEYS
    if unknown:
        raise ConfigError(f"server {name!r} has unknown keys: {sorted(unknown)}")
    if "command" not in raw:
        raise ConfigError(f"server {name!r} is missing command")
    if "language_id" not in raw:
        raise ConfigError(f"server {name!r} is missing language_id")
    command = _string_tuple(raw["command"], f"server {name!r} command", allow_empty=False)
    language_id = raw["language_id"]
    if not isinstance(language_id, str) or not language_id:
        raise ConfigError(f"server {name!r} language_id must be a non-empty string")
    extensions = _string_tuple(
        raw.get("extensions", []), f"server {name!r} extensions"
    )
    root_markers = _string_tuple(
        raw.get("root_markers", []), f"server {name!r} root_markers"
    )
    initialization_options = _dict_value(
        raw.get("initialization_options", {}),
        f"server {name!r} initialization_options",
    )
    settings = _dict_value(raw.get("settings", {}), f"server {name!r} settings")
    return ServerPreset(
        name=name,
        command=command,
        language_id=language_id,
        extensions=extensions,
        root_markers=root_markers,
        initialization_options=initialization_options,
        settings=settings,
    )


def load_presets(config_path: Path | None) -> dict[str, ServerPreset]:
    """Return built-in presets merged with servers from a TOML config file."""
    presets = {
        name: replace(
            preset,
            initialization_options=copy.deepcopy(preset.initialization_options),
            settings=copy.deepcopy(preset.settings),
        )
        for name, preset in BUILTIN_SERVERS.items()
    }
    if config_path is None:
        return presets
    try:
        data = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read config {config_path}: {exc}") from exc
    servers = data.get("servers", {})
    if not isinstance(servers, dict):
        raise ConfigError("'servers' must be a table")
    unknown_top = set(data) - {"servers"}
    if unknown_top:
        raise ConfigError(f"unknown top-level keys: {sorted(unknown_top)}")
    for name, raw in servers.items():
        presets[name] = _parse_server(name, raw)
    return presets


def resolve_server(
    name: str | None,
    server_cmd: str | None,
    language_id: str | None,
    presets: Mapping[str, ServerPreset],
    env: Mapping[str, str] | None = None,
) -> ServerPreset:
    """Select a preset by name or build an ad-hoc preset from a command line."""
    if (name is None) == (server_cmd is None):
        raise ConfigError("exactly one of --server or --server-cmd must be given")
    if name is not None:
        try:
            preset = presets[name]
        except KeyError as exc:
            raise ConfigError(f"unknown server preset: {name!r}") from exc
        if (
            preset.name == "jmltk"
            and preset.command == _JMLTK_DEFAULT_COMMAND
        ):
            environ = os.environ if env is None else env
            preset = replace(
                preset,
                command=(environ.get("JMLTK_LSP", "jmltk-lsp"), "--stdio"),
            )
    else:
        try:
            argv = tuple(shlex.split(server_cmd or ""))
        except ValueError as exc:
            raise ConfigError(f"invalid server command: {exc}") from exc
        if not argv:
            raise ConfigError("server command must not be empty")
        preset = ServerPreset(
            name="custom",
            command=argv,
            language_id="plaintext",
        )
    if language_id is not None:
        preset = replace(preset, language_id=language_id)
    return preset


def detect_root(file: Path, preset: ServerPreset) -> Path:
    """Find the nearest ancestor of file containing a preset root marker."""
    parent = Path(file).parent.resolve()
    current = parent
    while True:
        if any((current / marker).exists() for marker in preset.root_markers):
            return current
        if current.parent == current:
            return parent
        current = current.parent
