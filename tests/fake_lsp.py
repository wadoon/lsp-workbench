"""Deterministic fake LSP server driven by a JSON configuration file.

Run as ``python3 tests/fake_lsp.py`` with ``FAKE_LSP_CONFIG`` pointing at a
JSON config file (see ``tests/raw_lsp.py:write_config``).

Log formats:
- ``request_log`` appends one JSON object per received request or notification:
  ``{"method": <str>, "params": <any>}``.
- ``client_response_log`` appends one JSON object per client response to a
  server request: ``{"id": <any>, "result": <any>}`` or
  ``{"id": <any>, "error": <any>}``.
- ``server_requests[].expect``, when present, is validated against the client
  response (``"result"``, ``"error"``, or a literal expected result value);
  mismatches are reported on stderr without changing the log format.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from lsp_workbench.plan import METHODS

_KNOWN_METHODS = frozenset(spec.method for spec in METHODS)

_DEMO_RANGE = {
    "start": {"line": 0, "character": 0},
    "end": {"line": 0, "character": 4},
}


def _uri_path(uri: str) -> str:
    return unquote(urlparse(uri).path)


def _uri_filename(uri: str) -> str:
    return Path(_uri_path(uri)).name


def _uri_matches(uri: str, key: str) -> bool:
    if not uri or not key:
        return False
    path = _uri_path(uri)
    normalized = key.lstrip("/")
    return (
        Path(path).name == key
        or path == key
        or path.endswith("/" + normalized)
    )


class FakeLsp:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.root = config.get("root") or ""
        root_path = Path(self.root) if self.root else Path("/")
        self.demo_uri = (root_path / "Demo.java").as_uri()
        self.request_log_path = config.get("request_log")
        self.client_response_log_path = config.get("client_response_log")
        self.defaults = bool(config.get("defaults", False))
        self.capabilities = config.get("capabilities") or {}
        self.responses = config.get("responses") or {}
        self.errors = config.get("errors") or {}
        self.delays = config.get("delays") or {}
        self.crash_on = config.get("crash_on")
        self._next_server_id = 1
        self._tasks: set[asyncio.Task[Any]] = set()
        self._request_tasks: dict[Any, asyncio.Task[Any]] = {}
        self._diagnostic_tasks: dict[str, set[asyncio.Task[Any]]] = {}
        self._open_documents: set[str] = set()
        self._expected_client_responses: dict[Any, Any] = {}
        self._buffer = bytearray()
        self._exit_event: asyncio.Event | None = None
        self._shutdown_received = False
        self._exit_code = 0

    # -- IO --------------------------------------------------------------
    def _send(self, message: dict[str, Any]) -> None:
        body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        out = sys.stdout.buffer
        out.write(frame)
        out.flush()

    def _log_line(self, path: str | None, entry: dict[str, Any]) -> None:
        if not path:
            return
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")

    def _log_request(self, method: str, params: Any) -> None:
        self._log_line(self.request_log_path, {"method": method, "params": params})

    def _log_client_response(self, msg: dict[str, Any]) -> None:
        if "error" in msg:
            entry = {"id": msg.get("id"), "error": msg["error"]}
        else:
            entry = {"id": msg.get("id"), "result": msg.get("result")}
        self._log_line(self.client_response_log_path, entry)

    def _validate_client_response(self, msg: dict[str, Any]) -> None:
        msg_id = msg.get("id")
        if msg_id not in self._expected_client_responses:
            return
        expect = self._expected_client_responses.pop(msg_id)
        if expect == "error":
            ok = "error" in msg
        elif expect == "result":
            ok = "result" in msg
        else:
            ok = "result" in msg and msg.get("result") == expect
        if not ok:
            print(
                f"fake_lsp: response for {msg_id!r} did not match expect={expect!r}: {msg!r}",
                file=sys.stderr,
            )

    def _new_server_id(self) -> str:
        server_id = f"s{self._next_server_id}"
        self._next_server_id += 1
        return server_id

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # -- dispatch --------------------------------------------------------
    def _parse_frames(self) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        while True:
            header_end = self._buffer.find(b"\r\n\r\n")
            separator_len = 4
            if header_end < 0:
                alt = self._buffer.find(b"\n\n")
                if alt < 0:
                    return messages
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
                return messages
            body = bytes(self._buffer[body_start:body_end])
            del self._buffer[:body_end]
            messages.append(json.loads(body.decode("utf-8")))

    def _on_readable(self) -> None:
        try:
            chunk = os.read(sys.stdin.fileno(), 65536)
        except OSError:
            chunk = b""
        if not chunk:
            self._finish(exit_code=0)
            return
        self._buffer.extend(chunk)
        for message in self._parse_frames():
            self._handle_message(message)

    def _finish(self, exit_code: int) -> None:
        self._exit_code = exit_code
        if self._exit_event is not None:
            self._exit_event.set()

    def _handle_message(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params")
        if method is None:
            self._log_client_response(msg)
            self._validate_client_response(msg)
            return
        self._log_request(method, params)
        if "id" in msg:
            task = self._spawn(self._handle_request(msg))
            self._request_tasks[msg["id"]] = task
            task.add_done_callback(lambda _t, key=msg["id"]: self._request_tasks.pop(key, None))
            return
        self._handle_notification(method, params)

    def _handle_notification(self, method: str, params: Any) -> None:
        if method == "initialized":
            self._schedule_initialized()
        elif method == "exit":
            self._finish(exit_code=0 if self._shutdown_received else 1)
        elif method == "textDocument/didOpen":
            self._schedule_did_open(params or {})
        elif method == "textDocument/didClose":
            self._handle_did_close(params or {})
        elif method == "$/cancelRequest":
            cancel_id = (params or {}).get("id")
            task = self._request_tasks.get(cancel_id)
            if task is not None and not task.done():
                task.cancel()

    # -- request handling ------------------------------------------------
    def _error_response(self, msg_id: Any, spec: dict[str, Any]) -> None:
        error: dict[str, Any] = {
            "code": spec.get("code", -32603),
            "message": spec.get("message", "error"),
        }
        if "data" in spec:
            error["data"] = spec["data"]
        self._send({"jsonrpc": "2.0", "id": msg_id, "error": error})

    async def _handle_request(self, msg: dict[str, Any]) -> None:
        msg_id = msg["id"]
        method = msg["method"]
        params = msg.get("params")
        if self.crash_on == method:
            os._exit(1)
        delay = self.delays.get(method)
        if delay:
            try:
                await asyncio.sleep(float(delay))
            except asyncio.CancelledError:
                return
        if method in self.errors:
            self._error_response(msg_id, self.errors[method])
            return
        if method == "initialize":
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"capabilities": self.capabilities},
                }
            )
            return
        if method == "shutdown":
            self._shutdown_received = True
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": None})
            return
        if method in self.responses:
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": self.responses[method]})
            return
        if method == "textDocument/diagnostic":
            result = self._diagnostic_result(params)
            self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})
            return
        if self.defaults and method in _KNOWN_METHODS:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": self._default_result(method, params),
                }
            )
            return
        self._error_response(
            msg_id, {"code": -32601, "message": f"Method not found: {method}"}
        )

    def _diagnostic_result(self, params: Any) -> Any:
        params = params or {}
        uri = ((params.get("textDocument") or {}).get("uri")) or ""
        filename = _uri_filename(uri) if uri else ""
        pull = self.config.get("pull_diagnostics") or {}
        if filename in pull:
            return {"kind": "full", "items": pull[filename]}
        if uri in pull:
            return {"kind": "full", "items": pull[uri]}
        for key, diagnostics in pull.items():
            if _uri_matches(uri, key):
                return {"kind": "full", "items": diagnostics}
        return {"kind": "full", "items": []}

    def _default_result(self, method: str, params: Any) -> Any:
        location = {"uri": self.demo_uri, "range": _DEMO_RANGE}
        if method == "textDocument/hover":
            return {"contents": {"kind": "markdown", "value": "hover"}}
        if method in {
            "textDocument/definition",
            "textDocument/declaration",
            "textDocument/typeDefinition",
            "textDocument/implementation",
            "textDocument/references",
        }:
            return [location]
        if method == "textDocument/documentHighlight":
            return [{"range": _DEMO_RANGE, "kind": 1}]
        if method == "textDocument/completion":
            return {"isIncomplete": False, "items": []}
        if method == "textDocument/signatureHelp":
            return {"signatures": [], "activeSignature": 0, "activeParameter": 0}
        if method == "textDocument/prepareRename":
            return {"range": _DEMO_RANGE, "placeholder": "Demo"}
        if method == "textDocument/rename":
            return {
                "changes": {
                    self.demo_uri: [{"range": _DEMO_RANGE, "newText": "renamed"}]
                }
            }
        if method == "textDocument/linkedEditingRange":
            return {"ranges": [_DEMO_RANGE]}
        if method in {"codeLens/resolve", "inlayHint/resolve"}:
            if isinstance(params, dict):
                return params
            return {"range": _DEMO_RANGE} if method == "codeLens/resolve" else {
                "position": {"line": 0, "character": 0},
                "label": "hint",
            }
        if method == "documentLink/resolve":
            if isinstance(params, dict):
                return params
            return {"range": _DEMO_RANGE, "target": self.demo_uri}
        if method == "workspace/symbol":
            return []
        if method == "textDocument/documentColor":
            return []
        if method == "textDocument/semanticTokens/full":
            return {"data": []}
        if method == "textDocument/selectionRange":
            positions = (params or {}).get("positions") or []
            ranges = []
            for pos in positions:
                ranges.append(
                    {
                        "range": {
                            "start": pos,
                            "end": pos,
                        }
                    }
                )
            return ranges
        # Remaining registry methods are list-shaped results.
        return []

    # -- scheduled server-initiated messages -----------------------------
    def _schedule_initialized(self) -> None:
        for entry in self.config.get("dynamic_registrations") or []:
            self._spawn(self._send_delayed_dynamic(entry, register=True))
        for entry in self.config.get("dynamic_unregistrations") or []:
            self._spawn(self._send_delayed_dynamic(entry, register=False))
        for entry in self.config.get("server_logs") or []:
            self._spawn(self._send_delayed_log(entry))
        for entry in self.config.get("server_requests") or []:
            self._spawn(self._send_delayed_server_request(entry))

    async def _send_delayed_dynamic(self, entry: dict[str, Any], *, register: bool) -> None:
        delay_ms = float(entry.get("delay_ms", 0))
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        if register:
            registrations = entry.get("registrations") or []
            if not registrations:
                return
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": self._new_server_id(),
                    "method": "client/registerCapability",
                    "params": {"registrations": registrations},
                }
            )
        else:
            unregisterations = (
                entry.get("unregisterations")
                or entry.get("unregistrations")
                or entry.get("registrations")
                or []
            )
            if not unregisterations:
                return
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": self._new_server_id(),
                    "method": "client/unregisterCapability",
                    "params": {"unregisterations": unregisterations},
                }
            )

    async def _send_delayed_log(self, entry: dict[str, Any]) -> None:
        delay_ms = float(entry.get("delay_ms", 0))
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        method = (
            "window/showMessage"
            if entry.get("type") == "show"
            else "window/logMessage"
        )
        self._send(
            {
                "jsonrpc": "2.0",
                "method": method,
                "params": {
                    "type": entry.get("level", 3),
                    "message": entry.get("message", ""),
                },
            }
        )

    async def _send_delayed_server_request(self, entry: dict[str, Any]) -> None:
        delay_ms = float(entry.get("delay_ms", 0))
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        method = entry.get("method")
        if not method:
            return
        params = entry.get("params")
        msg_id = entry.get("id")
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if msg_id is not None:
            message["id"] = msg_id
            if "expect" in entry:
                self._expected_client_responses[msg_id] = entry["expect"]
        if params is not None:
            message["params"] = params
        self._send(message)

    def _schedule_did_open(self, params: dict[str, Any]) -> None:
        uri = ((params.get("textDocument") or {}).get("uri")) or ""
        if uri:
            self._open_documents.add(uri)
        push = self.config.get("push_diagnostics")
        if isinstance(push, dict):
            delay_ms = float(push.get("delay_ms", 0))
            for key, diagnostics in push.items():
                if key == "delay_ms" or not isinstance(diagnostics, list):
                    continue
                if _uri_matches(uri, key):
                    self._spawn_diagnostic(uri, diagnostics, delay_ms)
        late = self.config.get("late_push")
        late_entries: list[dict[str, Any]]
        if isinstance(late, dict):
            late_entries = [late]
        elif isinstance(late, list):
            late_entries = late
        else:
            late_entries = []
        for entry in late_entries:
            if _uri_matches(uri, entry.get("filename", "")):
                self._spawn_diagnostic(
                    uri,
                    entry.get("diagnostics") or [],
                    float(entry.get("delay_ms", 0)),
                )

    def _handle_did_close(self, params: dict[str, Any]) -> None:
        uri = ((params.get("textDocument") or {}).get("uri")) or ""
        if not uri:
            return
        self._open_documents.discard(uri)
        for task in self._diagnostic_tasks.pop(uri, set()):
            if not task.done():
                task.cancel()

    def _spawn_diagnostic(
        self, uri: str, diagnostics: list[Any], delay_ms: float
    ) -> None:
        task = self._spawn(
            self._send_delayed_diagnostics(uri, diagnostics, delay_ms)
        )
        pending = self._diagnostic_tasks.setdefault(uri, set())
        pending.add(task)

        def _cleanup(done: asyncio.Task[Any]) -> None:
            tasks_for_uri = self._diagnostic_tasks.get(uri)
            if tasks_for_uri is None:
                return
            tasks_for_uri.discard(done)
            if not tasks_for_uri:
                self._diagnostic_tasks.pop(uri, None)

        task.add_done_callback(_cleanup)

    async def _send_delayed_diagnostics(
        self, uri: str, diagnostics: list[Any], delay_ms: float
    ) -> None:
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        self._send(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri, "diagnostics": diagnostics},
            }
        )

    # -- main loop -------------------------------------------------------
    async def run(self) -> int:
        loop = asyncio.get_running_loop()
        self._exit_event = asyncio.Event()
        loop.add_reader(sys.stdin.fileno(), self._on_readable)
        try:
            await self._exit_event.wait()
        finally:
            loop.remove_reader(sys.stdin.fileno())
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return self._exit_code


def _load_config() -> dict[str, Any]:
    path = os.environ.get("FAKE_LSP_CONFIG")
    if not path:
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def main() -> int:
    config = _load_config()
    server = FakeLsp(config)
    return asyncio.run(server.run())


if __name__ == "__main__":
    sys.exit(main())
