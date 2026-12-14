"""Helpers for configuring the fake LSP server and starting an LspSession."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Sequence
from unittest import mock

from lsp_workbench.client import LspSession
from lsp_workbench.config import ServerPreset
from tests import raw_lsp


def make_fake(
    tmpdir: Path,
    root: Path,
    *,
    request_log: Path | None = None,
    **fake_overrides: Any,
) -> Path:
    """Write a fake-server config for ``root`` and return its path."""
    overrides = dict(fake_overrides)
    if request_log is not None:
        overrides["request_log"] = str(request_log)
    return raw_lsp.write_config(Path(tmpdir), Path(root), **overrides)


async def start_session(
    command: Sequence[str],
    root: Path,
    config: Path,
    **session_kwargs: Any,
) -> LspSession:
    """Start an :class:`LspSession` against the configured fake server."""
    preset = ServerPreset("fake", tuple(command), "java")
    session = LspSession(preset, Path(root), **session_kwargs)
    with mock.patch.dict(os.environ, {"FAKE_LSP_CONFIG": str(config)}):
        await session.start()
    return session


def read_request_methods(log: Path) -> list[str]:
    """Return the method names from the fake server's JSON-lines request log."""
    path = Path(log)
    if not path.exists():
        return []
    methods: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        methods.append(json.loads(line)["method"])
    return methods


def make_ws(case: unittest.TestCase, **fake_overrides: Any) -> tuple[Path, Path]:
    """Create a temporary workspace with ``Demo.java`` and a fake config."""
    tmpdir = tempfile.TemporaryDirectory()
    case.addCleanup(tmpdir.cleanup)
    root = Path(tmpdir.name) / "ws"
    root.mkdir()
    (root / "Demo.java").write_text("class Demo {}", encoding="utf-8")
    config = make_fake(Path(tmpdir.name), root, **fake_overrides)
    return root, config


def server_requests_fixture(name: str) -> dict[str, Any]:
    """Build fake overrides that issue server-to-client requests and log replies."""
    return {
        # The fake server runs with cwd=workspace root; ``..`` is the temp dir
        # where tests place the response log (root.parent).
        "client_response_log": str(Path("..") / name),
        "server_requests": [
            {
                "id": "s1",
                "method": "workspace/configuration",
                "params": {"items": [{"section": "x"}]},
            },
            {"id": "s2", "method": "workspace/workspaceFolders", "params": None},
            {
                "id": "s3",
                "method": "workspace/applyEdit",
                "params": {"edit": {"changes": {}}},
            },
            {"id": "s4", "method": "workspace/unknown", "params": {}},
            {
                "id": "s5",
                "method": "window/logMessage",
                "params": {"type": 3, "message": "hello"},
            },
        ],
    }
