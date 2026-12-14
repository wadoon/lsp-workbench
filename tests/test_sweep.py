"""Tests for the deterministic capability-gated sweep orchestration."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from lsp_workbench.plan import METHODS
from lsp_workbench.sweep import SweepConfig, run_sweep
from tests import fake_lsp
from tests.raw_lsp import FULL_CAPABILITIES
from tests.session_util import make_fake, read_request_methods, start_session


def _range(sl: int, sc: int, el: int, ec: int) -> dict[str, Any]:
    return {
        "start": {"line": sl, "character": sc},
        "end": {"line": el, "character": ec},
    }


def _read_entries(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [
        json.loads(line)
        for line in log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class SweepTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmpdir = Path(self.tmp.name)
        self.root = self.tmpdir / "ws"
        self.root.mkdir()
        self.demo = self.root / "Demo.java"
        self.demo.write_text("class Demo { int x; }", encoding="utf-8")
        self.diagnostics_file = self.root / "Diagnostics.java"
        self.diagnostics_file.write_text(
            "class Diagnostics { int y; }", encoding="utf-8"
        )

    async def _start(self, **overrides: Any):
        config = make_fake(self.tmpdir, self.root, **overrides)
        session = await start_session(
            [sys.executable, str(fake_lsp.__file__)], self.root, config
        )

        async def stop() -> None:
            try:
                await session.stop()
            except Exception:
                pass

        self.addAsyncCleanup(stop)
        return session

    async def test_full_sweep_issues_all_advertised_requests(self) -> None:
        log = self.tmpdir / "full-requests.jsonl"
        demo_range = _range(0, 0, 0, 4)
        responses = {
            "textDocument/codeLens": [
                {
                    "range": demo_range,
                    "command": {"title": "Run", "command": "fake.run"},
                }
            ],
            "textDocument/inlayHint": [
                {"position": {"line": 0, "character": 0}, "label": "int"}
            ],
            "textDocument/documentLink": [
                {"range": demo_range, "target": self.demo.as_uri()}
            ],
        }
        sess = await self._start(
            capabilities=dict(FULL_CAPABILITIES),
            responses=responses,
            request_log=log,
        )
        out = await run_sweep(sess, [(self.demo, "java")], self.root, SweepConfig())
        rep = out.files[0]
        for key in (
            "path",
            "uri",
            "language_id",
            "text",
            "atoms",
            "probes",
            "document_results",
            "workspace_results",
            "diagnostics",
            "semantic_tokens",
            "summary",
            "truncated",
        ):
            self.assertIn(key, rep)
        self.assertEqual(rep["path"], "Demo.java")
        self.assertEqual(rep["uri"], "Demo.java")
        self.assertEqual(rep["language_id"], "java")
        self.assertEqual(rep["text"], "class Demo { int x; }")
        self.assertEqual(
            [atom["text"] for atom in rep["atoms"]],
            ["class", "Demo", "int", "x"],
        )
        for key in (
            "capabilities",
            "initialize_result",
            "server_info",
            "server_log",
            "errors",
            "resolve_results",
            "total_atoms",
            "probes_issued",
        ):
            self.assertIn(key, rep)
        self.assertEqual(rep["total_atoms"], 4)
        self.assertEqual(rep["probes_issued"], 4)
        self.assertFalse(rep["truncated"])
        self.assertEqual(rep["summary"]["error"], 0)
        self.assertEqual(rep["summary"]["timeout"], 0)
        self.assertEqual(rep["summary"]["not_advertised"], 0)
        self.assertGreater(rep["summary"]["ok"], 0)
        self.assertFalse(out.server_failed)

        self.assertTrue(
            all(
                outcome["status"] == "ok"
                for outcome in rep["document_results"].values()
            )
        )
        self.assertIn("textDocument/selectionRange", rep["document_results"])
        self.assertTrue(
            all(entry["outcome"]["status"] == "ok" for entry in rep["resolve_results"])
        )
        self.assertEqual(
            {entry["method"] for entry in rep["resolve_results"]},
            {"codeLens/resolve", "inlayHint/resolve", "documentLink/resolve"},
        )
        self.assertEqual(
            [entry["query"] for entry in rep["workspace_results"]],
            sorted(["class", "Demo", "int", "x"]),
        )
        self.assertTrue(
            all(
                outcome["status"] == "ok"
                for probe in rep["probes"]
                for outcome in probe["results"].values()
            )
        )

        methods = read_request_methods(log)
        self.assertEqual(methods.count("textDocument/hover"), 4)
        self.assertEqual(methods.count("textDocument/definition"), 4)
        self.assertEqual(methods.count("textDocument/references"), 4)
        self.assertEqual(methods.count("textDocument/codeAction"), 4)
        self.assertEqual(methods.count("textDocument/rangeFormatting"), 4)
        self.assertEqual(methods.count("textDocument/selectionRange"), 1)
        self.assertEqual(methods.count("codeLens/resolve"), 1)
        self.assertEqual(methods.count("inlayHint/resolve"), 1)
        self.assertEqual(methods.count("documentLink/resolve"), 1)
        self.assertEqual(methods.count("workspace/symbol"), 4)
        self.assertNotIn("workspace/executeCommand", methods)
        self.assertNotIn("workspace/applyEdit", methods)
        for spec in METHODS:
            if spec.probe_kind == "document":
                self.assertIn(spec.method, methods)

    async def test_probe_cap_bounds_all_atom_derived_probes(self) -> None:
        sess = await self._start(capabilities={"hoverProvider": True})
        out = await run_sweep(
            sess, [(self.demo, "java")], self.root, SweepConfig(max_probes=2)
        )
        rep = out.files[0]
        self.assertTrue(rep["truncated"])
        self.assertEqual(rep["probes_issued"], 2)
        self.assertGreater(rep["total_atoms"], 2)
        self.assertEqual(len(rep["atoms"]), 2)
        self.assertEqual(len(rep["probes"]), 4)

    async def test_errors_timeouts_and_not_advertised_are_recorded(self) -> None:
        log = self.tmpdir / "outcomes.jsonl"
        sess = await self._start(
            capabilities={"hoverProvider": True, "definitionProvider": True},
            errors={
                "textDocument/hover": {"code": -32603, "message": "boom"},
            },
            delays={"textDocument/definition": 5.0},
            request_log=log,
        )
        out = await run_sweep(
            sess, [(self.demo, "java")], self.root, SweepConfig(timeout=0.2)
        )
        rep = out.files[0]
        first = rep["probes"][0]["results"]
        self.assertEqual(first["textDocument/hover"]["status"], "error")
        self.assertEqual(first["textDocument/hover"]["error"]["code"], -32603)
        self.assertEqual(first["textDocument/definition"]["status"], "timeout")
        self.assertEqual(
            first["textDocument/references"]["status"], "not_advertised"
        )
        self.assertEqual(
            first["textDocument/references"],
            {"status": "not_advertised", "result": None, "error": None},
        )
        methods = read_request_methods(log)
        self.assertNotIn("textDocument/references", methods)
        self.assertGreater(rep["summary"]["timeout"], 0)
        self.assertGreater(rep["summary"]["not_advertised"], 0)

    async def test_not_advertised_placeholders_cover_each_probe_kind(self) -> None:
        log = self.tmpdir / "not-advertised.jsonl"
        sess = await self._start(
            capabilities={
                "hoverProvider": True,
                "codeActionProvider": True,
            },
            request_log=log,
        )
        out = await run_sweep(sess, [(self.demo, "java")], self.root, SweepConfig())
        rep = out.files[0]
        position_methods = [m.method for m in METHODS if m.probe_kind == "position"]
        range_methods = [m.method for m in METHODS if m.probe_kind == "range"]
        position_probes = [p for p in rep["probes"] if p["kind"] == "position"]
        range_probes = [p for p in rep["probes"] if p["kind"] == "range"]
        self.assertEqual(len(position_probes), 4)
        self.assertEqual(len(range_probes), 4)
        for probe in position_probes:
            self.assertEqual(list(probe["results"]), position_methods)
            self.assertEqual(
                probe["results"]["textDocument/hover"]["status"], "ok"
            )
            for method in position_methods:
                if method == "textDocument/hover":
                    continue
                self.assertEqual(
                    probe["results"][method],
                    {"status": "not_advertised", "result": None, "error": None},
                )
        for probe in range_probes:
            self.assertEqual(list(probe["results"]), range_methods)
            self.assertEqual(
                probe["results"]["textDocument/codeAction"]["status"], "ok"
            )
            self.assertEqual(
                probe["results"]["textDocument/rangeFormatting"],
                {"status": "not_advertised", "result": None, "error": None},
            )
        self.assertEqual(
            rep["summary"]["not_advertised"],
            len(position_probes) * (len(position_methods) - 1)
            + len(range_probes) * (len(range_methods) - 1),
        )
        methods = read_request_methods(log)
        self.assertNotIn("textDocument/references", methods)
        self.assertNotIn("textDocument/rangeFormatting", methods)

    async def test_server_crash_mid_sweep(self) -> None:
        log = self.tmpdir / "crash.jsonl"
        sess = await self._start(
            capabilities={"hoverProvider": True},
            crash_on="textDocument/hover",
            request_log=log,
        )
        out = await run_sweep(
            sess,
            [(self.demo, "java"), (self.diagnostics_file, "java")],
            self.root,
            SweepConfig(),
        )
        self.assertTrue(out.server_failed)
        self.assertEqual(len(out.files), 1)
        rep = out.files[0]
        statuses = [
            p["results"].get("textDocument/hover", {}).get("status")
            for p in rep["probes"]
        ]
        self.assertIn("error", statuses)
        self.assertTrue(any("server exited" in e for e in rep["errors"]))
        self.assertGreater(rep["summary"]["error"], 0)
        self.assertEqual(read_request_methods(log).count("textDocument/hover"), 1)

    async def test_server_dead_before_file_starts_skips_open(self) -> None:
        log = self.tmpdir / "dead-open.jsonl"
        sess = await self._start(
            capabilities={"hoverProvider": True},
            crash_on="textDocument/hover",
            request_log=log,
        )
        outcome = await sess.request(
            "textDocument/hover",
            {
                "textDocument": {"uri": self.demo.as_uri()},
                "position": {"line": 0, "character": 0},
            },
        )
        self.assertEqual(
            outcome.error,
            {"code": None, "message": "server exited unexpectedly"},
        )
        for _ in range(40):
            if not sess.alive:
                break
            await asyncio.sleep(0.05)
        self.assertFalse(sess.alive)
        self.assertNotIn("textDocument/didOpen", read_request_methods(log))
        open_mock = mock.AsyncMock()
        with mock.patch.object(sess, "open_file", open_mock):
            out = await run_sweep(
                sess,
                [(self.demo, "java"), (self.diagnostics_file, "java")],
                self.root,
                SweepConfig(),
            )
        open_mock.assert_not_awaited()
        self.assertTrue(out.server_failed)
        self.assertEqual(len(out.files), 1)
        rep = out.files[0]
        position_probes = [
            probe for probe in rep["probes"] if probe["kind"] == "position"
        ]
        self.assertTrue(position_probes)
        for probe in position_probes:
            self.assertEqual(
                probe["results"]["textDocument/hover"],
                {
                    "status": "error",
                    "result": None,
                    "error": {
                        "code": None,
                        "message": "server exited unexpectedly",
                    },
                },
            )
        self.assertTrue(any("server exited" in e for e in rep["errors"]))
        self.assertNotIn("textDocument/didOpen", read_request_methods(log))

    async def test_concurrency_output_identical(self) -> None:
        overrides: dict[str, Any] = {
            "capabilities": {
                "hoverProvider": True,
                "definitionProvider": True,
                "codeActionProvider": True,
                "workspaceSymbolProvider": True,
                "documentSymbolProvider": True,
            },
            "delays": {"textDocument/hover": 0.01},
        }
        sess1 = await self._start(**overrides)
        sess2 = await self._start(**overrides)
        files = [(self.demo, "java"), (self.diagnostics_file, "java")]
        a = await run_sweep(
            sess1, files, self.root, SweepConfig(concurrency=1)
        )
        b = await run_sweep(
            sess2, files, self.root, SweepConfig(concurrency=3)
        )
        self.assertEqual(
            json.dumps(a.files, sort_keys=True),
            json.dumps(b.files, sort_keys=True),
        )
        self.assertEqual(json.dumps(a.files), json.dumps(b.files))

    async def test_workspace_path_scrubbed_everywhere(self) -> None:
        root_text = str(self.root)
        definition_location = {
            "uri": self.demo.as_uri(),
            "range": _range(0, 0, 0, 5),
        }
        sess = await self._start(
            capabilities={
                "hoverProvider": True,
                "definitionProvider": True,
                "referencesProvider": True,
                "experimentalProvider": {"note": f"at {root_text}/Demo.java"},
            },
            responses={
                "textDocument/hover": {
                    "contents": {
                        "kind": "markdown",
                        "value": f"hover at {root_text}/Demo.java",
                    }
                },
                "textDocument/definition": [definition_location],
            },
            errors={
                "textDocument/references": {
                    "code": -32603,
                    "message": f"failed at {root_text}/Demo.java",
                }
            },
            server_logs=[
                {
                    "type": "log",
                    "level": 3,
                    "message": f"logged at {root_text}/Demo.java",
                }
            ],
            push_diagnostics={
                "Demo.java": [
                    {
                        "range": _range(0, 0, 0, 5),
                        "message": f"diagnostic at {root_text}/Demo.java",
                        "source": f"source {root_text}/Demo.java",
                        "code": f"{root_text}/E1",
                        "codeDescription": {
                            "href": f"{root_text}/Demo.java",
                        },
                        "relatedInformation": [
                            {
                                "location": {
                                    "uri": self.demo.as_uri(),
                                    "range": _range(0, 0, 0, 4),
                                },
                                "message": f"related at {root_text}/Demo.java",
                            }
                        ],
                        "data": {"where": f"{root_text}/Demo.java"},
                    }
                ]
            },
        )
        out = await run_sweep(sess, [(self.demo, "java")], self.root, SweepConfig())
        rep = out.files[0]
        hover = rep["probes"][0]["results"]["textDocument/hover"]
        self.assertEqual(hover["status"], "ok")
        self.assertIn("Demo.java", hover["result"]["markdown"])
        self.assertNotIn(root_text, hover["result"]["markdown"])
        definition = rep["probes"][0]["results"]["textDocument/definition"]
        self.assertEqual(definition["status"], "ok")
        location = definition["result"]["locations"][0]
        self.assertEqual(location["workspace_path"], "Demo.java")
        self.assertEqual(location["uri"], "Demo.java")
        self.assertEqual(location["path"], "Demo.java")
        self.assertEqual(location["snippet"], "class Demo { int x; }")
        references = rep["probes"][0]["results"]["textDocument/references"]
        self.assertEqual(references["status"], "error")
        self.assertIn("Demo.java", references["error"]["message"])
        self.assertNotIn(root_text, references["error"]["message"])
        diagnostic = rep["diagnostics"][0]
        self.assertEqual(diagnostic["message"], "diagnostic at Demo.java")
        self.assertEqual(diagnostic["source"], "source Demo.java")
        self.assertEqual(diagnostic["code"], "E1")
        self.assertEqual(
            diagnostic["codeDescription"], {"href": "Demo.java"}
        )
        self.assertEqual(
            diagnostic["relatedInformation"][0]["message"],
            "related at Demo.java",
        )
        self.assertEqual(
            diagnostic["relatedInformation"][0]["location"]["uri"],
            "Demo.java",
        )
        self.assertEqual(diagnostic["data"], {"where": "Demo.java"})
        self.assertEqual(rep["server_log"][0]["message"], "logged at Demo.java")
        self.assertEqual(rep["uri"], "Demo.java")
        self.assertNotIn(root_text, rep["uri"])
        self.assertIn(
            "Demo.java", rep["capabilities"]["base"]["experimentalProvider"]["note"]
        )
        self.assertIn("experimentalProvider", rep["capabilities"]["unprobed"])
        self.assertEqual(rep["text"], "class Demo { int x; }")
        self.assertNotIn(root_text, json.dumps(rep))

    async def test_diagnostics_freeze_used_for_code_action_context(self) -> None:
        log = self.tmpdir / "diagnostics-freeze.jsonl"
        push_range = _range(0, 0, 0, 5)
        pull_range = _range(0, 6, 0, 10)
        late_range = _range(0, 11, 0, 12)
        sess = await self._start(
            capabilities={
                "codeActionProvider": True,
                "diagnosticProvider": True,
            },
            push_diagnostics={
                "Demo.java": [
                    {
                        "range": push_range,
                        "message": "push diag",
                        "severity": 1,
                    }
                ]
            },
            pull_diagnostics={
                "Demo.java": [
                    {
                        "range": pull_range,
                        "message": "pull diag",
                        "severity": 1,
                    }
                ]
            },
            late_push={
                "filename": "Demo.java",
                "diagnostics": [
                    {"range": late_range, "message": "late diag", "severity": 1}
                ],
                "delay_ms": 350,
            },
            delays={"textDocument/codeAction": 0.05},
            request_log=log,
        )
        out = await run_sweep(sess, [(self.demo, "java")], self.root, SweepConfig())
        rep = out.files[0]
        self.assertEqual(
            sorted(d["message"] for d in rep["diagnostics"]),
            ["pull diag", "push diag"],
        )
        entries = _read_entries(log)
        code_actions = [
            entry for entry in entries if entry["method"] == "textDocument/codeAction"
        ]
        self.assertTrue(code_actions)
        seen: list[str] = []
        for entry in code_actions:
            diagnostics = entry["params"]["context"]["diagnostics"]
            seen.extend(d["message"] for d in diagnostics)
        self.assertIn("push diag", seen)
        self.assertIn("pull diag", seen)
        self.assertNotIn("late diag", seen)
        self.assertTrue(set(seen) <= {"push diag", "pull diag"})

    async def test_formatting_edit_preview_preserves_crlf(self) -> None:
        log = self.tmpdir / "crlf.jsonl"
        crlf_text = "class A {\r\nint x;\r\n}\r\n"
        crlf_file = self.root / "Crlf.java"
        crlf_file.write_bytes(crlf_text.encode("utf-8"))
        sess = await self._start(
            capabilities={"documentFormattingProvider": True},
            responses={
                "textDocument/formatting": [
                    {
                        "range": _range(0, 0, 1, 5),
                        "newText": "X",
                    }
                ]
            },
            request_log=log,
        )
        out = await run_sweep(
            sess, [(crlf_file, "java")], self.root, SweepConfig()
        )
        rep = out.files[0]
        self.assertEqual(rep["text"], crlf_text)
        outcome = rep["document_results"]["textDocument/formatting"]
        self.assertEqual(outcome["status"], "ok")
        edits = outcome["result"]["edits"]
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["old_text"], "class A {\r\nint x")
        self.assertEqual(edits[0]["new_text"], "X")
        self.assertEqual(edits[0]["workspace_path"], "Crlf.java")
        entries = _read_entries(log)
        did_open = next(
            entry for entry in entries if entry["method"] == "textDocument/didOpen"
        )
        self.assertEqual(did_open["params"]["textDocument"]["text"], crlf_text)


if __name__ == "__main__":
    unittest.main()
