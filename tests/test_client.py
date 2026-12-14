"""Tests for the pygls-based LSP session client."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from lsprotocol import types

from lsp_workbench.client import (
    LspSession,
    LspStartError,
    Outcome,
    OutcomeStatus,
    to_plain,
)
from lsp_workbench.config import ServerPreset
from tests import fake_lsp
from tests.session_util import (
    make_ws,
    read_request_methods,
    server_requests_fixture,
    start_session,
)

def _temp_log(case: unittest.TestCase, name: str) -> Path:
    fd, path = tempfile.mkstemp(prefix=name)
    os.close(fd)
    log = Path(path)
    case.addCleanup(lambda: log.unlink(missing_ok=True))
    return log


def _hover_params(root: Path) -> types.HoverParams:
    return types.HoverParams(
        text_document=types.TextDocumentIdentifier(uri=(root / "Demo.java").as_uri()),
        position=types.Position(line=0, character=6),
    )


def _definition_params(root: Path) -> types.DefinitionParams:
    return types.DefinitionParams(
        text_document=types.TextDocumentIdentifier(uri=(root / "Demo.java").as_uri()),
        position=types.Position(line=0, character=6),
    )


def _completion_params(root: Path) -> types.CompletionParams:
    return types.CompletionParams(
        text_document=types.TextDocumentIdentifier(uri=(root / "Demo.java").as_uri()),
        position=types.Position(line=0, character=6),
    )


def _reference_params(root: Path) -> types.ReferenceParams:
    return types.ReferenceParams(
        text_document=types.TextDocumentIdentifier(uri=(root / "Demo.java").as_uri()),
        position=types.Position(line=0, character=6),
        context=types.ReferenceContext(include_declaration=True),
    )


class ClientTest(unittest.IsolatedAsyncioTestCase):
    async def _start(self, root: Path, cfg: Path, **kwargs):
        sess = await start_session(
            [sys.executable, str(fake_lsp.__file__)], root, cfg, **kwargs
        )

        async def _stop() -> None:
            try:
                await sess.stop()
            except Exception:
                pass

        self.addAsyncCleanup(_stop)
        return sess

    async def test_initialize_capabilities_and_stop(self):
        root, cfg = make_ws(self, capabilities={"hoverProvider": True})
        sess = await self._start(root, cfg)
        self.assertTrue(sess.supports("textDocument/hover"))
        self.assertFalse(sess.supports("textDocument/definition"))
        self.assertTrue(sess.initialize_result["capabilities"]["hoverProvider"])
        self.assertIsNone(sess.server_info)
        self.assertTrue(sess.alive)
        await sess.stop()
        self.assertFalse(sess.alive)
        # stopping twice is harmless
        await sess.stop()

    async def test_initialize_request_parameters(self):
        log = _temp_log(self, "init-log")
        root, cfg = make_ws(self, capabilities={"hoverProvider": True}, request_log=log)
        sess = await self._start(
            root, cfg, initialization_options={"analysis": {"strict": True}}
        )
        entries = [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        init = next(e for e in entries if e["method"] == "initialize")
        params = init["params"]
        self.assertEqual(params["rootUri"], root.as_uri())
        self.assertEqual(params["workspaceFolders"][0]["uri"], root.as_uri())
        self.assertEqual(params["initializationOptions"], {"analysis": {"strict": True}})
        self.assertEqual(
            params["capabilities"]["general"]["positionEncodings"], ["utf-16"]
        )
        self.assertTrue(params["capabilities"]["workspace"]["configuration"])
        self.assertIn("initialized", read_request_methods(log))
        await sess.stop()

    async def test_plain_dict_params_are_structured_for_wire(self):
        log = _temp_log(self, "plain-params-log")
        root, cfg = make_ws(
            self, capabilities={"hoverProvider": True}, request_log=log
        )
        sess = await self._start(root, cfg)
        uri = (root / "Demo.java").as_uri()
        outcome = await sess.request(
            "textDocument/hover",
            {
                "textDocument": {"uri": uri},
                "position": {"line": 0, "character": 6},
            },
        )
        self.assertEqual(outcome.status, OutcomeStatus.OK)
        entries = [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        hover = next(e for e in entries if e["method"] == "textDocument/hover")
        self.assertEqual(
            hover["params"],
            {
                "textDocument": {"uri": uri},
                "position": {"line": 0, "character": 6},
            },
        )
        await sess.stop()

    async def test_request_outcomes(self):
        log = _temp_log(self, "request-log")
        root, cfg = make_ws(
            self,
            capabilities={
                "hoverProvider": True,
                "definitionProvider": True,
                "completionProvider": True,
            },
            errors={"textDocument/definition": {"code": -32603, "message": "boom"}},
            delays={"textDocument/completion": 5.0},
            responses={
                "textDocument/hover": {
                    "contents": {"kind": "markdown", "value": "hover"}
                }
            },
            request_log=log,
        )
        sess = await self._start(root, cfg)
        ok = await sess.request("textDocument/hover", _hover_params(root))
        self.assertEqual(ok.status, OutcomeStatus.OK)
        self.assertEqual(ok.result["contents"]["value"], "hover")
        self.assertEqual(ok.result["contents"]["kind"], "markdown")
        self.assertIs(type(ok.result), dict)
        self.assertEqual(
            ok.to_json(),
            {"status": "ok", "result": ok.result, "error": None},
        )

        na = await sess.request("textDocument/references", _reference_params(root))
        self.assertEqual(na.status, OutcomeStatus.NOT_ADVERTISED)
        self.assertIsNone(na.result)
        self.assertIsNone(na.error)
        self.assertEqual(na.to_json()["status"], "not_advertised")

        err = await sess.request("textDocument/definition", _definition_params(root))
        self.assertEqual(err.status, OutcomeStatus.ERROR)
        self.assertEqual(err.error["code"], -32603)
        self.assertEqual(err.error["message"], "boom")

        slow = await sess.request(
            "textDocument/completion", _completion_params(root), timeout=0.2
        )
        self.assertEqual(slow.status, OutcomeStatus.TIMEOUT)
        self.assertIsNone(slow.result)
        self.assertIsNone(slow.error)

        for _ in range(20):
            methods = read_request_methods(log)
            if "$/cancelRequest" in methods:
                break
            await asyncio.sleep(0.05)
        self.assertIn("$/cancelRequest", read_request_methods(log))
        cancel_entries = [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip() and "$/cancelRequest" in line
        ]
        self.assertTrue(str(cancel_entries[0]["params"]["id"]).startswith("lspwb-"))

        # later request still succeeds (fake handles concurrently)
        again = await sess.request("textDocument/hover", _hover_params(root))
        self.assertEqual(again.status, OutcomeStatus.OK)
        await sess.stop()

    async def test_dynamic_registration_and_unregistration(self):
        root, cfg = make_ws(
            self,
            capabilities={"hoverProvider": True},
            dynamic_registrations=[
                {
                    "delay_ms": 50,
                    "registrations": [
                        {
                            "id": "r1",
                            "method": "textDocument/references",
                            "registerOptions": {},
                        }
                    ],
                }
            ],
        )
        sess = await self._start(root, cfg, registration_wait=0.5)
        self.assertTrue(sess.supports("textDocument/references"))
        self.assertTrue(
            any(
                e.get("method") == "textDocument/references"
                for e in sess.registrations_log
            )
        )
        await sess.stop()

        root2, cfg2 = make_ws(
            self,
            capabilities={"hoverProvider": True},
            dynamic_registrations=[
                {
                    "delay_ms": 800,
                    "registrations": [
                        {
                            "id": "r2",
                            "method": "textDocument/completion",
                            "registerOptions": {},
                        }
                    ],
                }
            ],
        )
        sess2 = await self._start(root2, cfg2, registration_wait=0.3)
        self.assertFalse(sess2.supports("textDocument/completion"))
        for _ in range(30):
            if any(
                e.get("method") == "textDocument/completion"
                for e in sess2.registrations_log
            ):
                break
            await asyncio.sleep(0.05)
        self.assertTrue(
            any(
                e.get("method") == "textDocument/completion"
                for e in sess2.registrations_log
            )
        )
        self.assertFalse(sess2.supports("textDocument/completion"))
        await sess2.stop()

    async def test_dynamic_unregistration_removes_capability(self):
        root, cfg = make_ws(
            self,
            capabilities={"hoverProvider": True},
            dynamic_registrations=[
                {
                    "delay_ms": 0,
                    "registrations": [
                        {
                            "id": "r1",
                            "method": "textDocument/references",
                            "registerOptions": {},
                        }
                    ],
                }
            ],
            dynamic_unregistrations=[
                {
                    "delay_ms": 50,
                    "unregisterations": [
                        {"id": "r1", "method": "textDocument/references"}
                    ],
                }
            ],
        )
        sess = await self._start(root, cfg, registration_wait=0.5)
        self.assertFalse(sess.supports("textDocument/references"))
        self.assertTrue(
            any(
                e.get("action") == "register"
                and e.get("method") == "textDocument/references"
                for e in sess.registrations_log
            )
        )
        self.assertTrue(
            any(
                e.get("action") == "unregister"
                and e.get("method") == "textDocument/references"
                for e in sess.registrations_log
            )
        )
        await sess.stop()

    async def test_diagnostics_barrier_merges_push_and_pull_and_freezes(self):
        diagnostic_provider = {
            "identifier": "fake",
            "interFileDependencies": False,
            "workspaceDiagnostics": False,
        }
        item_a = {
            "range": {
                "start": {"line": 0, "character": 0},
                "end": {"line": 0, "character": 1},
            },
            "severity": 1,
            "source": "fake",
            "message": "A",
        }
        item_b = {
            "range": {
                "start": {"line": 0, "character": 2},
                "end": {"line": 0, "character": 3},
            },
            "severity": 2,
            "source": "fake",
            "message": "B",
        }
        item_c = {
            "range": {
                "start": {"line": 0, "character": 4},
                "end": {"line": 0, "character": 5},
            },
            "severity": 3,
            "source": "fake",
            "message": "C",
        }
        root, cfg = make_ws(
            self,
            capabilities={"diagnosticProvider": diagnostic_provider},
            push_diagnostics={"Demo.java": [item_a, item_b]},
            pull_diagnostics={"Demo.java": [dict(item_b)]},
            late_push={
                "filename": "Demo.java",
                "delay_ms": 400,
                "diagnostics": [item_c],
            },
        )
        sess = await self._start(root, cfg)
        path = root / "Demo.java"
        await sess.open_file(path, "java", "class Demo {}")
        snap = await sess.wait_diagnostics(path)
        self.assertEqual([d["message"] for d in snap], ["A", "B"])
        self.assertEqual(snap[0]["severity"], 1)
        self.assertEqual(snap[1]["severity"], 2)
        for _ in range(30):
            if sess.late_push_diagnostics:
                break
            await asyncio.sleep(0.05)
        late = [
            item["message"]
            for entry in sess.late_push_diagnostics
            for item in entry["diagnostics"]
        ]
        self.assertEqual(late, ["C"])
        self.assertEqual(
            [d["message"] for d in sess.diagnostics_snapshot(path)], ["A", "B"]
        )
        await sess.stop()

    async def test_push_diagnostics_normalized_without_pull(self):
        root, cfg = make_ws(
            self,
            capabilities={"hoverProvider": True},
            push_diagnostics={
                "Demo.java": [
                    {
                        "range": {
                            "start": {"line": 1, "character": 2},
                            "end": {"line": 1, "character": 4},
                        },
                        "message": "push only",
                    }
                ]
            },
        )
        sess = await self._start(root, cfg)
        path = root / "Demo.java"
        await sess.open_file(path, "java", "class Demo {}")
        snap = await sess.wait_diagnostics(path)
        self.assertEqual(len(snap), 1)
        self.assertEqual(snap[0]["message"], "push only")
        self.assertEqual(snap[0]["range"]["start"], {"line": 1, "character": 2})
        self.assertIsNone(snap[0]["severity"])
        self.assertIsNone(snap[0]["code"])
        self.assertIsNone(snap[0]["source"])
        self.assertEqual(sess.diagnostics_snapshot(path), snap)
        self.assertEqual(sess.diagnostics_snapshot(root / "missing.java"), [])
        await sess.stop()

    async def test_server_requests_and_logs(self):
        root, cfg = make_ws(self, **server_requests_fixture("client_responses.jsonl"))
        log = root.parent / "client_responses.jsonl"
        with self.assertLogs("pygls", level="WARNING") as captured:
            sess = await self._start(root, cfg, settings={"lint": True})
        self.assertTrue(
            any("workspace/unknown" in line for line in captured.output),
            captured.output,
        )
        for _ in range(50):
            if log.exists() and len(log.read_text().splitlines()) >= 4:
                break
            await asyncio.sleep(0.05)
        responses = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(responses[0]["result"], [{"lint": True}])
        self.assertEqual(responses[1]["result"][0]["uri"], root.as_uri())
        self.assertEqual(responses[2]["result"], {"applied": False})
        self.assertEqual(responses[3]["error"]["code"], -32601)
        self.assertEqual(sess.server_log[0].message, "hello")
        self.assertEqual(sess.server_log[0].level, "info")
        await sess.stop()

    async def test_server_logs_show_and_log_levels(self):
        root, cfg = make_ws(
            self,
            capabilities={"hoverProvider": True},
            server_logs=[
                {"type": "log", "level": 2, "message": "careful"},
                {"type": "show", "level": 1, "message": "broken"},
                {"type": "log", "level": 4, "message": "detail"},
            ],
        )
        sess = await self._start(root, cfg, registration_wait=0.3)
        for _ in range(20):
            if len(sess.server_log) >= 3:
                break
            await asyncio.sleep(0.05)
        logs = [(entry.level, entry.message) for entry in sess.server_log]
        self.assertEqual(
            logs,
            [("warning", "careful"), ("error", "broken"), ("log", "detail")],
        )
        await sess.stop()

    async def test_start_failure(self):
        root, _cfg = make_ws(self)
        with self.assertRaises(LspStartError):
            await LspSession(
                ServerPreset(
                    "bad",
                    (sys.executable, "-c", "import sys; sys.exit(1)"),
                    "java",
                ),
                root,
            ).start()

    async def test_start_failure_missing_command(self):
        root, _cfg = make_ws(self)
        with self.assertRaises(LspStartError):
            await LspSession(
                ServerPreset("missing", ("/nonexistent/lspwb-no-such-binary",), "java"),
                root,
            ).start()

    async def test_start_failure_initialize_timeout(self):
        root, cfg = make_ws(self, delays={"initialize": 5.0})
        sess = LspSession(
            ServerPreset("slow", (sys.executable, str(fake_lsp.__file__)), "java"),
            root,
            timeout=0.2,
        )
        old = os.environ.get("FAKE_LSP_CONFIG")
        os.environ["FAKE_LSP_CONFIG"] = str(cfg)
        try:
            with self.assertRaises(LspStartError):
                await sess.start()
        finally:
            if old is None:
                os.environ.pop("FAKE_LSP_CONFIG", None)
            else:
                os.environ["FAKE_LSP_CONFIG"] = old

    async def test_open_close_notifications_logged(self):
        log = _temp_log(self, "open-close-log")
        root, cfg = make_ws(
            self, capabilities={"hoverProvider": True}, request_log=log
        )
        sess = await self._start(root, cfg)
        path = root / "Demo.java"
        await sess.open_file(path, "java")
        await sess.close_file(path)
        for _ in range(40):
            entries = [
                json.loads(line)
                for line in log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            if any(e["method"] == "textDocument/didClose" for e in entries):
                break
            await asyncio.sleep(0.05)
        entries = [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        methods = [e["method"] for e in entries]
        self.assertIn("textDocument/didOpen", methods)
        self.assertIn("textDocument/didClose", methods)
        opened = next(e for e in entries if e["method"] == "textDocument/didOpen")
        item = opened["params"]["textDocument"]
        self.assertEqual(item["uri"], path.as_uri())
        self.assertEqual(item["languageId"], "java")
        self.assertEqual(item["version"], 1)
        self.assertEqual(item["text"], "class Demo {}")
        closed = next(e for e in entries if e["method"] == "textDocument/didClose")
        self.assertEqual(
            closed["params"]["textDocument"]["uri"], path.as_uri()
        )
        await sess.stop()

    async def test_server_crash_returns_error_outcomes(self):
        root, cfg = make_ws(
            self,
            capabilities={"hoverProvider": True},
            crash_on="textDocument/hover",
        )
        sess = await self._start(root, cfg)
        outcome = await sess.request("textDocument/hover", _hover_params(root))
        self.assertEqual(outcome.status, OutcomeStatus.ERROR)
        self.assertEqual(
            outcome.error,
            {"code": None, "message": "server exited unexpectedly"},
        )
        for _ in range(20):
            if not sess.alive:
                break
            await asyncio.sleep(0.05)
        self.assertFalse(sess.alive)
        again = await sess.request("textDocument/hover", _hover_params(root))
        self.assertEqual(again.status, OutcomeStatus.ERROR)
        self.assertEqual(
            again.error,
            {"code": None, "message": "server exited unexpectedly"},
        )
        await sess.stop()

    async def test_to_plain_and_outcome_helpers(self):
        hover = types.Hover(
            contents=types.MarkupContent(
                kind=types.MarkupKind.Markdown, value="hi"
            )
        )
        self.assertEqual(
            to_plain(hover), {"contents": {"kind": "markdown", "value": "hi"}}
        )
        self.assertEqual(
            to_plain([types.Position(line=1, character=2)]),
            [{"line": 1, "character": 2}],
        )
        self.assertEqual(
            Outcome(OutcomeStatus.OK, result={"x": 1}).to_json(),
            {"status": "ok", "result": {"x": 1}, "error": None},
        )
