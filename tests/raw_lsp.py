"""Synchronous stdio JSON-RPC client used by the test suite."""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import time
from pathlib import Path
from typing import Any

from lsp_workbench.plan import METHODS

FULL_CAPABILITIES: dict[str, Any] = {}
for _spec in METHODS:
    _parts = _spec.capability.split(".")
    _root = _parts[0]
    if _root == "renameProvider":
        FULL_CAPABILITIES[_root] = {"prepareProvider": True}
    elif "resolveProvider" in _parts:
        _existing = FULL_CAPABILITIES.get(_root)
        _value = _existing if isinstance(_existing, dict) else {}
        _value.setdefault("resolveProvider", True)
        FULL_CAPABILITIES[_root] = _value
    else:
        FULL_CAPABILITIES.setdefault(_root, True)


def write_config(directory: Path, root: Path, **overrides: Any) -> Path:
    """Write a fake-server config JSON file and return its path."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    config: dict[str, Any] = {
        "root": str(root),
        "defaults": True,
    }
    config.update(overrides)
    path = directory / "fake_lsp_config.json"
    path.write_text(json.dumps(config, indent=2, sort_keys=True), encoding="utf-8")
    return path


def _encode_frame(message: dict[str, Any]) -> bytes:
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


class RawLsp:
    """Minimal synchronous LSP client speaking Content-Length framed JSON-RPC."""

    def __init__(self, command: list[str], cwd: Path, env: dict[str, str]):
        merged_env = os.environ.copy()
        merged_env.update(env)
        self.proc = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=merged_env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        assert self.proc.stdin is not None
        assert self.proc.stdout is not None
        self._stdin = self.proc.stdin
        self._stdout = self.proc.stdout
        self._fd = self._stdout.fileno()
        self._selector = selectors.DefaultSelector()
        self._selector.register(self._fd, selectors.EVENT_READ)
        self._buffer = bytearray()
        self._next_id = 1
        self._closed = False
        self._eof = False
        self.notifications: list[dict[str, Any]] = []

    # -- framing ---------------------------------------------------------
    def _try_pop_message(self) -> dict[str, Any] | None:
        header_end = self._buffer.find(b"\r\n\r\n")
        separator_len = 4
        if header_end < 0:
            alt = self._buffer.find(b"\n\n")
            if alt < 0:
                return None
            header_end = alt
            separator_len = 2
        header = bytes(self._buffer[:header_end]).decode("ascii", errors="replace")
        content_length: int | None = None
        for line in header.splitlines():
            if line.lower().startswith("content-length:"):
                content_length = int(line.split(":", 1)[1].strip())
                break
        if content_length is None:
            raise ValueError(f"missing Content-Length header: {header!r}")
        body_start = header_end + separator_len
        body_end = body_start + content_length
        if len(self._buffer) < body_end:
            return None
        body = bytes(self._buffer[body_start:body_end])
        del self._buffer[:body_end]
        return json.loads(body.decode("utf-8"))

    def _write(self, message: dict[str, Any]) -> None:
        if self._closed or self.proc.stdin is None:
            raise BrokenPipeError("RawLsp is closed")
        try:
            self._stdin.write(_encode_frame(message))
            self._stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise BrokenPipeError("server process closed its input") from exc

    # -- public API ------------------------------------------------------
    def send_request_raw(self, method: str, params: Any = None) -> str:
        request_id = str(self._next_id)
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self._write(message)
        return request_id

    def notify(self, method: str, params: Any = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._write(message)

    def respond(self, msg_id: Any, result: Any) -> None:
        self._write({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def recv(self, timeout: float = 5.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while True:
            message = self._try_pop_message()
            if message is not None:
                return message
            if self._eof:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            events = self._selector.select(remaining)
            if not events:
                return None
            try:
                chunk = os.read(self._fd, 65536)
            except OSError:
                self._eof = True
                return None
            if not chunk:
                self._eof = True
                return None
            self._buffer.extend(chunk)

    def request(self, method: str, params: Any = None, timeout: float = 10.0) -> dict[str, Any]:
        request_id = self.send_request_raw(method, params)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                try:
                    self.notify("$/cancelRequest", {"id": request_id})
                except BrokenPipeError:
                    pass
                raise TimeoutError(f"no response to {method!r} within {timeout}s")
            message = self.recv(remaining)
            if message is None:
                try:
                    self.notify("$/cancelRequest", {"id": request_id})
                except BrokenPipeError:
                    pass
                raise TimeoutError(f"no response to {method!r} within {timeout}s")
            if "method" in message:
                self.notifications.append(message)
                continue
            if message.get("id") == request_id:
                return message

    def wait(self, timeout: float = 5.0) -> int | None:
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._selector.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        for stream in (self.proc.stdin, self.proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
