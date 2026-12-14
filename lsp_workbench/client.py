"""LSP session over pygls: startup, requests, notifications, and diagnostics."""

from __future__ import annotations

import asyncio
import copy
import enum
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lsprotocol import types
from lsprotocol.converters import get_converter
from pygls.exceptions import JsonRpcException
from pygls.lsp.client import BaseLanguageClient
from pygls.protocol import (
    JsonRPCNotification,
    JsonRPCRequestMessage,
    JsonRPCResponseMessage,
    LanguageServerProtocol,
)

from lsp_workbench.config import ServerPreset
from lsp_workbench.plan import CapabilitySnapshot

CONVERTER = get_converter()


def to_plain(value: Any) -> Any:
    """Convert lsprotocol/attrs values into plain JSON-like dicts and lists."""
    if isinstance(value, enum.Enum):
        return to_plain(value.value)
    if hasattr(value, "__attrs_attrs__"):
        return to_plain(CONVERTER.unstructure(value))
    if isinstance(value, dict):
        return {key: to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(item) for item in value]
    return value


CLIENT_CAPABILITIES: types.ClientCapabilities = CONVERTER.structure(
    {
        "workspace": {
            "configuration": True,
            "workspaceFolders": True,
        },
        "textDocument": {
            "hover": {"contentFormat": ["markdown"]},
            "completion": {
                "completionItem": {"snippetSupport": False},
            },
            "documentSymbol": {"hierarchicalDocumentSymbolSupport": True},
            "codeAction": {
                "codeActionLiteralSupport": {
                    "codeActionKind": {
                        "valueSet": ["quickfix", "refactor", "source"]
                    }
                },
                "dataSupport": True,
            },
            "semanticTokens": {
                "requests": {"full": True},
                "tokenTypes": [],
                "tokenModifiers": [],
                "formats": ["relative"],
            },
            "diagnostic": {
                "dynamicRegistration": True,
                "relatedDocumentSupport": False,
            },
            "inlayHint": {"dynamicRegistration": True},
            "codeLens": {"dynamicRegistration": True},
            "publishDiagnostics": {
                "relatedInformation": True,
                "tagSupport": {"valueSet": [1, 2]},
            },
        },
        "general": {"positionEncodings": ["utf-16"]},
    },
    types.ClientCapabilities,
)


class LspStartError(Exception):
    """Raised when the server process cannot be spawned or initialized."""


class OutcomeStatus(str, enum.Enum):
    OK = "ok"
    ERROR = "error"
    TIMEOUT = "timeout"
    NOT_ADVERTISED = "not_advertised"


@dataclass(frozen=True)
class Outcome:
    status: OutcomeStatus
    result: Any = None
    error: dict[str, Any] | None = None

    def to_json(self) -> dict[str, Any]:
        status = (
            self.status.value
            if isinstance(self.status, enum.Enum)
            else str(self.status)
        )
        return {"status": status, "result": self.result, "error": self.error}


@dataclass(frozen=True)
class ServerLogEntry:
    level: str
    message: str


_LOG_LEVELS = {1: "error", 2: "warning", 3: "info", 4: "log"}


def _level_name(value: Any) -> str:
    if isinstance(value, enum.Enum):
        value = value.value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _LOG_LEVELS.values():
            return lowered
        if lowered == "warn":
            return "warning"
        try:
            value = int(lowered)
        except ValueError:
            return lowered or "log"
    try:
        return _LOG_LEVELS.get(int(value), "log")
    except (TypeError, ValueError):
        return "log"


def _int_or_default(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_diagnostic(item: Any) -> dict[str, Any]:
    plain = to_plain(item)
    if not isinstance(plain, dict):
        plain = {}
    raw_range = plain.get("range")
    if not isinstance(raw_range, dict):
        raw_range = {}
    raw_start = raw_range.get("start")
    if not isinstance(raw_start, dict):
        raw_start = {}
    raw_end = raw_range.get("end")
    if not isinstance(raw_end, dict):
        raw_end = {}

    normalized = dict(plain)
    normalized["range"] = {
        "start": {
            "line": _int_or_default(raw_start.get("line")),
            "character": _int_or_default(raw_start.get("character")),
        },
        "end": {
            "line": _int_or_default(raw_end.get("line")),
            "character": _int_or_default(raw_end.get("character")),
        },
    }
    severity = plain.get("severity")
    if severity is not None:
        try:
            severity = int(severity)
        except (TypeError, ValueError):
            severity = None
    normalized["severity"] = severity
    normalized["code"] = plain.get("code")
    source = plain.get("source")
    normalized["source"] = None if source is None else str(source)
    message = plain.get("message")
    normalized["message"] = "" if message is None else str(message)
    return normalized


def _diagnostic_key(diagnostic: dict[str, Any]) -> tuple[Any, ...]:
    range_ = diagnostic["range"]
    start = range_["start"]
    end = range_["end"]
    code = diagnostic.get("code")
    try:
        hash(code)
    except TypeError:
        code = json.dumps(code, sort_keys=True, default=str)
    return (
        start["line"],
        start["character"],
        end["line"],
        end["character"],
        diagnostic.get("severity"),
        code,
        diagnostic.get("source"),
        diagnostic.get("message"),
    )


def _diagnostic_sort_key(diagnostic: dict[str, Any]) -> tuple[Any, ...]:
    range_ = diagnostic["range"]
    start = range_["start"]
    end = range_["end"]
    severity = diagnostic.get("severity")
    try:
        severity_key = int(severity) if severity is not None else 0
    except (TypeError, ValueError):
        severity_key = 0
    return (
        start["line"],
        start["character"],
        end["line"],
        end["character"],
        severity_key,
        diagnostic.get("source") or "",
        diagnostic.get("message") or "",
    )


class _TrackingProtocol(LanguageServerProtocol):
    """Protocol subclass that timestamps messages and keeps payloads plain.

    pygls' default structuring rejects some capability shapes that servers
    emit in practice (e.g. ``completionProvider: true``) and converts unknown
    results to namedtuples. Keeping JSON-RPC payloads as plain dicts is both
    more tolerant of hostile servers and exactly what the sweep consumes.
    """

    session: LspSession | None = None

    def structure_message(self, data: Any) -> Any:
        if not isinstance(data, dict) or "jsonrpc" not in data:
            return data
        version = data.get("jsonrpc")
        if "id" in data and "method" in data:
            return JsonRPCRequestMessage(
                id=data.get("id"),
                method=data.get("method", ""),
                params=data.get("params"),
                jsonrpc=version,
            )
        if "id" in data and "error" in data:
            raw_error = data.get("error")
            if isinstance(raw_error, dict):
                error = types.ResponseError(
                    code=_int_or_default(raw_error.get("code"), -32603),
                    message=str(raw_error.get("message", "")),
                    data=raw_error.get("data"),
                )
            else:
                error = types.ResponseError(
                    code=-32603, message=str(raw_error)
                )
            return types.ResponseErrorMessage(
                id=data.get("id"), error=error, jsonrpc=version
            )
        if "id" in data:
            return JsonRPCResponseMessage(
                id=data.get("id"),
                result=data.get("result"),
                jsonrpc=version,
            )
        method = data.get("method")
        if isinstance(method, str) and method:
            return JsonRPCNotification(
                method=method,
                params=data.get("params"),
                jsonrpc=version,
            )
        return data

    def handle_message(self, message: Any) -> None:
        session = self.session
        if session is not None:
            session._note_server_message()
        super().handle_message(message)


_SERVER_EXITED_ERROR = {"code": None, "message": "server exited unexpectedly"}


class LspSession:
    """One language-server process speaking LSP over stdio via pygls."""

    def __init__(
        self,
        preset: ServerPreset,
        root: Path,
        *,
        timeout: float = 10.0,
        diagnostics_wait: float = 1.5,
        registration_wait: float = 0.5,
        initialization_options: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self._preset = preset
        self._root = self._path_key(root)
        self._timeout = timeout
        self._diagnostics_wait = diagnostics_wait
        self._registration_wait = registration_wait
        self._initialization_options = (
            copy.deepcopy(initialization_options)
            if initialization_options is not None
            else copy.deepcopy(preset.initialization_options)
        )
        self._settings = (
            copy.deepcopy(settings)
            if settings is not None
            else copy.deepcopy(preset.settings)
        )

        self._client: BaseLanguageClient | None = None
        self._capabilities = CapabilitySnapshot(base={})
        self._capabilities_frozen = False
        self._initialize_result: dict[str, Any] = {}
        self._server_info: dict[str, Any] | None = None
        self._server_log: list[ServerLogEntry] = []
        self._registrations_log: list[dict[str, Any]] = []
        self._registrations_by_id: dict[Any, tuple[str, Any]] = {}
        self._dynamic_overlay: dict[str, Any] = {}
        self._last_server_message: float | None = None
        self._next_request_id = 0

        self._opened_docs: dict[Path, str] = {}
        self._push_diagnostics: dict[str, list[dict[str, Any]]] = {}
        self._push_last_time: dict[str, float] = {}
        self._frozen_diagnostics: dict[Path, list[dict[str, Any]]] = {}
        self._frozen_uris: set[str] = set()
        self._late_push_diagnostics: list[dict[str, Any]] = []

    # -- paths and state -------------------------------------------------
    @staticmethod
    def _path_key(path: Path) -> Path:
        absolute = os.path.abspath(str(Path(path)))
        return Path(os.path.normpath(absolute))

    def _uri_for_path(self, path: Path) -> str:
        return self._path_key(path).as_uri()

    def _note_server_message(self) -> None:
        try:
            self._last_server_message = asyncio.get_running_loop().time()
        except RuntimeError:
            self._last_server_message = time.monotonic()

    @property
    def capabilities(self) -> CapabilitySnapshot:
        return self._capabilities

    @property
    def initialize_result(self) -> dict[str, Any]:
        return copy.deepcopy(self._initialize_result)

    @property
    def server_info(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._server_info)

    @property
    def server_log(self) -> list[ServerLogEntry]:
        return list(self._server_log)

    @property
    def registrations_log(self) -> list[dict[str, Any]]:
        return [dict(entry) for entry in self._registrations_log]

    @property
    def late_push_diagnostics(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._late_push_diagnostics)

    @property
    def alive(self) -> bool:
        client = self._client
        if client is None:
            return False
        server = getattr(client, "_server", None)
        if server is None or server.returncode is not None:
            return False
        try:
            if client.stopped:
                return False
        except Exception:
            return False
        return True

    def supports(self, method: str) -> bool:
        return self._capabilities.supports_method(method)

    def diagnostics_snapshot(self, path: Path) -> list[dict[str, Any]]:
        key = self._path_key(path)
        return copy.deepcopy(self._frozen_diagnostics.get(key, []))

    # -- outbound parameter conversion -----------------------------------
    @staticmethod
    def _prepare_outbound_params(method: str, params: Any) -> Any:
        if params is None:
            return None
        if isinstance(params, dict):
            entry = types.METHOD_TO_TYPES.get(method)
            params_type = entry[2] if entry and len(entry) > 2 else None
            if params_type is not None:
                return CONVERTER.structure(params, params_type)
        return params

    # -- server message handlers -----------------------------------------
    def _register_handlers(self, client: BaseLanguageClient) -> None:
        @client.feature("workspace/configuration")
        def workspace_configuration(params):
            return [copy.deepcopy(self._settings)]

        @client.feature("workspace/workspaceFolders")
        def workspace_folders(params):
            return [{"uri": self._root.as_uri(), "name": self._root.name}]

        @client.feature("window/workDoneProgress/create")
        def work_done_progress_create(params):
            return None

        @client.feature("window/showMessageRequest")
        def show_message_request(params):
            return None

        @client.feature("workspace/applyEdit")
        def apply_edit(params):
            return {"applied": False}

        @client.feature("client/registerCapability")
        def register_capability(params):
            self._on_register_capability(params)
            return None

        @client.feature("client/unregisterCapability")
        def unregister_capability(params):
            self._on_unregister_capability(params)
            return None

        @client.feature("textDocument/publishDiagnostics")
        def publish_diagnostics(params):
            self._on_publish_diagnostics(params)

        @client.feature("window/logMessage")
        def log_message(params):
            self._append_server_log(params)

        @client.feature("window/showMessage")
        def show_message(params):
            self._append_server_log(params)

        @client.feature("$/progress")
        def progress(params):
            return None

        @client.feature("telemetry/event")
        def telemetry(params):
            return None

    def _on_register_capability(self, params: Any) -> None:
        plain = to_plain(params)
        if not isinstance(plain, dict):
            return
        registrations = plain.get("registrations")
        if not isinstance(registrations, list):
            return
        for registration in registrations:
            if not isinstance(registration, dict):
                continue
            method = registration.get("method")
            if not isinstance(method, str) or not method:
                continue
            reg_id = registration.get("id")
            options = registration.get("registerOptions")
            if options is None:
                options = registration.get("options")
            self._registrations_log.append(
                {"action": "register", "id": reg_id, "method": method}
            )
            try:
                self._registrations_by_id[reg_id] = (method, options)
            except TypeError:
                pass
            if not self._capabilities_frozen:
                self._dynamic_overlay[method] = options if options else True

    def _on_unregister_capability(self, params: Any) -> None:
        plain = to_plain(params)
        if not isinstance(plain, dict):
            return
        entries = plain.get("unregisterations")
        if entries is None:
            entries = plain.get("unregistrations")
        if entries is None:
            entries = plain.get("registrations")
        if not isinstance(entries, list):
            entries = []
        for entry in entries:
            if isinstance(entry, dict):
                reg_id = entry.get("id")
                method = entry.get("method")
            elif isinstance(entry, (str, int)):
                reg_id = entry
                method = None
            else:
                continue
            try:
                known = self._registrations_by_id.pop(reg_id, None)
            except TypeError:
                known = None
            if known is not None:
                method = method or known[0]
            self._registrations_log.append(
                {"action": "unregister", "id": reg_id, "method": method}
            )
            if not self._capabilities_frozen and isinstance(method, str) and method:
                still_registered = any(
                    registered_method == method
                    for registered_method, _ in self._registrations_by_id.values()
                )
                if not still_registered:
                    self._dynamic_overlay.pop(method, None)

    def _append_server_log(self, params: Any) -> None:
        plain = to_plain(params)
        if not isinstance(plain, dict):
            plain = {}
        level = _level_name(plain.get("type"))
        message = plain.get("message")
        self._server_log.append(
            ServerLogEntry(
                level=level,
                message="" if message is None else str(message),
            )
        )

    def _on_publish_diagnostics(self, params: Any) -> None:
        plain = to_plain(params)
        if not isinstance(plain, dict):
            return
        uri = plain.get("uri")
        if not isinstance(uri, str) or not uri:
            return
        raw_items = plain.get("diagnostics")
        if not isinstance(raw_items, list):
            raw_items = []
        items = [_normalize_diagnostic(item) for item in raw_items]
        try:
            now = asyncio.get_running_loop().time()
        except RuntimeError:
            now = time.monotonic()
        self._push_last_time[uri] = now
        if uri in self._frozen_uris:
            self._late_push_diagnostics.append({"uri": uri, "diagnostics": items})
        else:
            self._push_diagnostics[uri] = items

    # -- lifecycle -------------------------------------------------------
    async def _wait_registration_quiescence(self) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time()
        deadline = start + max(0.0, self._registration_wait)
        quiet_period = 0.25
        last = self._last_server_message if self._last_server_message is not None else start
        if last < start:
            last = start
        await asyncio.sleep(0)
        while True:
            now = loop.time()
            if (
                self._last_server_message is not None
                and self._last_server_message > last
            ):
                last = self._last_server_message
            if now >= deadline:
                break
            quiet = now - last
            if quiet >= quiet_period:
                break
            wake = min(deadline, last + quiet_period)
            await asyncio.sleep(max(0.0, wake - now))

    async def start(self) -> None:
        client = BaseLanguageClient(
            "lsp-workbench", "0.1.0", protocol_cls=_TrackingProtocol
        )
        if isinstance(client.protocol, _TrackingProtocol):
            client.protocol.session = self
        self._client = client
        self._register_handlers(client)
        self._last_server_message = None
        self._capabilities_frozen = False
        try:
            command = tuple(self._preset.command)
            if not command:
                raise LspStartError("server command must not be empty")
            await asyncio.wait_for(
                client.start_io(command[0], *command[1:], cwd=str(self._root)),
                timeout=self._timeout,
            )
            initialize_params = types.InitializeParams(
                process_id=None,
                root_uri=self._root.as_uri(),
                capabilities=CLIENT_CAPABILITIES,
                workspace_folders=[
                    types.WorkspaceFolder(
                        uri=self._root.as_uri(), name=self._root.name
                    )
                ],
                initialization_options=self._initialization_options,
            )
            init_result = await asyncio.wait_for(
                client.initialize_async(initialize_params),
                timeout=self._timeout,
            )
            init_plain = to_plain(init_result)
            if not isinstance(init_plain, dict):
                init_plain = {"capabilities": {}}
            capabilities_plain = init_plain.get("capabilities")
            if not isinstance(capabilities_plain, dict):
                capabilities_plain = {}
            server_info = init_plain.get("serverInfo")
            if server_info is None:
                server_info = init_plain.get("server_info")
            self._initialize_result = init_plain
            self._server_info = (
                server_info if isinstance(server_info, dict) else None
            )

            self._last_server_message = asyncio.get_running_loop().time()
            prepared_initialized = self._prepare_outbound_params(
                "initialized", types.InitializedParams()
            )
            client.protocol.notify("initialized", prepared_initialized)
            await self._wait_registration_quiescence()

            self._capabilities = CapabilitySnapshot(
                base=copy.deepcopy(capabilities_plain),
                registered=copy.deepcopy(self._dynamic_overlay),
            )
            self._capabilities_frozen = True
        except Exception as exc:
            await self._cleanup_client(graceful=False)
            if isinstance(exc, LspStartError):
                raise
            raise LspStartError(str(exc)) from exc

    async def _cleanup_client(self, *, graceful: bool) -> None:
        client = self._client
        if client is None:
            return
        server = getattr(client, "_server", None)

        if graceful and server is not None and server.returncode is None:
            try:
                await self._send_request_outcome(
                    "shutdown",
                    None,
                    timeout=min(self._timeout, 2.0),
                    cancel_on_timeout=False,
                )
            except Exception:
                pass
            try:
                prepared_exit = self._prepare_outbound_params("exit", None)
                client.protocol.notify("exit", prepared_exit)
            except Exception:
                pass
            try:
                await asyncio.wait_for(server.wait(), timeout=1.0)
            except Exception:
                pass

        if server is not None and server.returncode is None:
            try:
                server.terminate()
            except Exception:
                pass
            try:
                await asyncio.wait_for(server.wait(), timeout=1.0)
            except Exception:
                pass
        if server is not None and server.returncode is None:
            try:
                server.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(server.wait(), timeout=1.0)
            except Exception:
                pass

        try:
            client._stop_event.set()
        except Exception:
            pass
        if server is not None and server.stdin is not None:
            try:
                server.stdin.close()
            except Exception:
                pass
        tasks = list(getattr(client, "_async_tasks", []))
        if tasks:
            pending: list[asyncio.Task[Any]] = tasks
            try:
                _done, pending = await asyncio.wait(tasks, timeout=1.0)
            except Exception:
                pass
            for task in pending:
                if not task.done():
                    task.cancel()
            if pending:
                try:
                    await asyncio.gather(*pending, return_exceptions=True)
                except Exception:
                    pass
        if server is not None:
            stdin = getattr(server, "stdin", None)
            if stdin is not None:
                wait_closed = getattr(stdin, "wait_closed", None)
                if wait_closed is not None:
                    try:
                        await asyncio.wait_for(wait_closed(), timeout=0.5)
                    except Exception:
                        pass
            transport = getattr(server, "_transport", None)
            if transport is not None:
                try:
                    transport.close()
                except Exception:
                    pass

        self._client = None

    async def stop(self) -> None:
        await self._cleanup_client(graceful=True)

    # -- requests and notifications --------------------------------------
    async def _send_request_outcome(
        self,
        method: str,
        params: Any,
        *,
        timeout: float,
        cancel_on_timeout: bool = True,
    ) -> Outcome:
        client = self._client
        if client is None or not self.alive:
            return Outcome(
                OutcomeStatus.ERROR, error=dict(_SERVER_EXITED_ERROR)
            )
        self._next_request_id += 1
        request_id = f"lspwb-{self._next_request_id}"
        try:
            prepared = self._prepare_outbound_params(method, params)
            future = client.protocol.send_request_async(
                method, prepared, msg_id=request_id
            )
            result = await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError:
            if cancel_on_timeout and self.alive:
                try:
                    cancel_params = self._prepare_outbound_params(
                        "$/cancelRequest", {"id": request_id}
                    )
                    client.protocol.notify("$/cancelRequest", cancel_params)
                except Exception:
                    pass
            return Outcome(OutcomeStatus.TIMEOUT)
        except JsonRpcException as exc:
            error: dict[str, Any] = {
                "code": exc.code,
                "message": exc.message,
            }
            data = getattr(exc, "data", None)
            if data is not None:
                error["data"] = to_plain(data)
            return Outcome(OutcomeStatus.ERROR, error=error)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not self.alive:
                return Outcome(
                    OutcomeStatus.ERROR, error=dict(_SERVER_EXITED_ERROR)
                )
            return Outcome(
                OutcomeStatus.ERROR,
                error={
                    "code": None,
                    "message": str(exc) or exc.__class__.__name__,
                },
            )
        return Outcome(OutcomeStatus.OK, result=to_plain(result))

    async def request(
        self,
        method: str,
        params: Any | None = None,
        *,
        timeout: float | None = None,
    ) -> Outcome:
        if not self.supports(method):
            return Outcome(OutcomeStatus.NOT_ADVERTISED)
        if self._client is None or not self.alive:
            return Outcome(
                OutcomeStatus.ERROR, error=dict(_SERVER_EXITED_ERROR)
            )
        effective_timeout = self._timeout if timeout is None else timeout
        return await self._send_request_outcome(
            method,
            params,
            timeout=effective_timeout,
            cancel_on_timeout=True,
        )

    async def notify(self, method: str, params: Any | None = None) -> None:
        client = self._client
        if client is None or not self.alive:
            return
        try:
            prepared = self._prepare_outbound_params(method, params)
            client.protocol.notify(method, prepared)
        except Exception:
            return
        await asyncio.sleep(0)

    # -- documents and diagnostics ---------------------------------------
    async def open_file(
        self, path: Path, language_id: str, text: str | None = None
    ) -> None:
        file_path = Path(path)
        key = self._path_key(file_path)
        if text is None:
            text = file_path.read_text(encoding="utf-8")
        uri = self._uri_for_path(file_path)

        self._frozen_diagnostics.pop(key, None)
        self._frozen_uris.discard(uri)
        self._push_diagnostics.pop(uri, None)
        self._push_last_time.pop(uri, None)

        params = types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(
                uri=uri,
                language_id=language_id,
                version=1,
                text=text,
            )
        )
        await self.notify("textDocument/didOpen", params)
        self._opened_docs[key] = uri

    async def close_file(self, path: Path) -> None:
        file_path = Path(path)
        key = self._path_key(file_path)
        uri = self._opened_docs.pop(key, None) or self._uri_for_path(file_path)
        params = types.DidCloseTextDocumentParams(
            text_document=types.TextDocumentIdentifier(uri=uri)
        )
        await self.notify("textDocument/didClose", params)

    async def wait_diagnostics(self, path: Path) -> list[dict[str, Any]]:
        file_path = Path(path)
        key = self._path_key(file_path)
        if key in self._frozen_diagnostics:
            return copy.deepcopy(self._frozen_diagnostics[key])
        uri = self._opened_docs.get(key) or self._uri_for_path(file_path)

        loop = asyncio.get_running_loop()
        start = loop.time()
        deadline = start + max(0.0, self._diagnostics_wait)
        quiet_period = 0.25
        last = self._push_last_time.get(uri, start)
        await asyncio.sleep(0)
        while True:
            now = loop.time()
            recorded = self._push_last_time.get(uri)
            if recorded is not None and recorded > last:
                last = recorded
            if now >= deadline:
                break
            quiet = now - last
            if quiet >= quiet_period:
                break
            wake = min(deadline, last + quiet_period)
            await asyncio.sleep(max(0.0, wake - now))

        pull_items: list[Any] = []
        if self.supports("textDocument/diagnostic"):
            outcome = await self.request(
                "textDocument/diagnostic",
                types.DocumentDiagnosticParams(
                    text_document=types.TextDocumentIdentifier(uri=uri),
                    previous_result_id=None,
                ),
            )
            if outcome.status is OutcomeStatus.OK and isinstance(
                outcome.result, dict
            ):
                items = outcome.result.get("items")
                if isinstance(items, list):
                    pull_items = items

        combined = list(pull_items) + list(
            self._push_diagnostics.get(uri, [])
        )
        seen: set[tuple[Any, ...]] = set()
        merged: list[dict[str, Any]] = []
        for raw in combined:
            diagnostic = _normalize_diagnostic(raw)
            diagnostic_key = _diagnostic_key(diagnostic)
            if diagnostic_key in seen:
                continue
            seen.add(diagnostic_key)
            merged.append(diagnostic)
        merged.sort(key=_diagnostic_sort_key)

        self._frozen_diagnostics[key] = copy.deepcopy(merged)
        self._frozen_uris.add(uri)
        return merged
