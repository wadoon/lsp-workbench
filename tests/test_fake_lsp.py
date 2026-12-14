import json, tempfile, unittest
from pathlib import Path
from tests.raw_lsp import RawLsp, write_config, FULL_CAPABILITIES
from tests import fake_lsp

class FakeLspTest(unittest.TestCase):
    def start(self, **overrides):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        root = Path(d.name) / "ws"; root.mkdir(); (root / "Demo.java").write_text("class Demo {}")
        cfg = write_config(Path(d.name), root=root, **overrides)
        env = {"FAKE_LSP_CONFIG": str(cfg)}
        import sys
        p = RawLsp([sys.executable, str(Path(fake_lsp.__file__))], cwd=root, env=env)
        self.addCleanup(p.close)
        return p, root

    def test_initialize_and_configured_hover(self):
        p, root = self.start(capabilities={"hoverProvider": True},
                             responses={"textDocument/hover": {"contents": {"kind": "markdown", "value": "hi"}}})
        init = p.request("initialize", {"processId": None, "rootUri": root.as_uri(), "capabilities": {}})
        self.assertTrue(init["result"]["capabilities"]["hoverProvider"])
        p.notify("initialized", {})
        res = p.request("textDocument/hover", {"textDocument": {"uri": (root / "Demo.java").as_uri()},
                                               "position": {"line": 0, "character": 0}})
        self.assertEqual(res["result"]["contents"]["value"], "hi")

    def test_error_and_non_blocking_delay(self):
        p, root = self.start(capabilities=FULL_CAPABILITIES,
                             errors={"textDocument/definition": {"code": -32603, "message": "boom"}},
                             delays={"textDocument/completion": 5.0},
                             responses={"textDocument/hover": {"contents": {"kind": "plaintext", "value": "ok"}}})
        p.request("initialize", {"capabilities": {}}); p.notify("initialized", {})
        err = p.request("textDocument/definition", {"textDocument": {"uri": "file:///x"}, "position": {"line": 0, "character": 0}})
        self.assertEqual(err["error"]["code"], -32603)
        self.assertEqual(err["error"]["message"], "boom")
        p.notify("textDocument/didOpen", {"textDocument": {"uri": "file:///x", "languageId": "java", "version": 1, "text": "class X {}"}})
        import time; t0 = time.monotonic()
        ok = p.request("textDocument/hover", {"textDocument": {"uri": "file:///x"}, "position": {"line": 0, "character": 0}})
        self.assertEqual(ok["result"]["contents"]["value"], "ok")
        self.assertLess(time.monotonic() - t0, 2.0)  # delayed method did not block

    def test_push_diagnostics_on_didopen_and_request_log(self):
        log = Path(tempfile.mkstemp()[1])
        self.addCleanup(lambda: log.unlink(missing_ok=True))
        p, root = self.start(capabilities={"hoverProvider": True}, request_log=str(log),
                             push_diagnostics={"Demo.java": [{"range": {"start": {"line": 0, "character": 0},
                                                                          "end": {"line": 0, "character": 1}},
                                                               "message": "d", "severity": 1}]})
        p.request("initialize", {"capabilities": {}}); p.notify("initialized", {})
        p.notify("textDocument/didOpen", {"textDocument": {"uri": (root / "Demo.java").as_uri(),
                                                           "languageId": "java", "version": 1, "text": "class Demo {}"}})
        msg = p.recv(5.0)
        self.assertEqual(msg["method"], "textDocument/publishDiagnostics")
        self.assertEqual(msg["params"]["diagnostics"][0]["message"], "d")
        methods = [json.loads(line)["method"] for line in log.read_text().splitlines()]
        self.assertIn("textDocument/didOpen", methods)

    def test_dynamic_registration_and_crash(self):
        p, root = self.start(capabilities={"hoverProvider": True},
                             dynamic_registrations=[{"delay_ms": 0, "registrations": [
                                 {"id": "r1", "method": "textDocument/references", "registerOptions": {}}]}])
        p.request("initialize", {"capabilities": {}}); p.notify("initialized", {})
        reg = p.recv(5.0)
        self.assertEqual(reg["method"], "client/registerCapability")
        self.assertEqual(reg["params"]["registrations"][0]["method"], "textDocument/references")
        p.respond(reg["id"], None)
        p.close()
        p2, _ = self.start(capabilities=FULL_CAPABILITIES, crash_on="textDocument/hover")
        p2.request("initialize", {"capabilities": {}}); p2.notify("initialized", {})
        p2.notify("textDocument/didOpen", {"textDocument": {"uri": "file:///x", "languageId": "java", "version": 1, "text": ""}})
        p2.send_request_raw("textDocument/hover", {"textDocument": {"uri": "file:///x"}, "position": {"line": 0, "character": 0}})
        self.assertIsNone(p2.recv(3.0))
        self.assertIsNotNone(p2.wait(3.0))

    def test_didclose_cancels_pending_push_and_late_diagnostics(self):
        p, root = self.start(
            capabilities={"hoverProvider": True},
            push_diagnostics={"Demo.java": [{"range": {"start": {"line": 0, "character": 0},
                                                         "end": {"line": 0, "character": 1}},
                                              "message": "push", "severity": 1}],
                              "delay_ms": 200},
            late_push={"filename": "Demo.java", "delay_ms": 250,
                       "diagnostics": [{"range": {"start": {"line": 0, "character": 0},
                                                  "end": {"line": 0, "character": 1}},
                                        "message": "late", "severity": 2}]})
        p.request("initialize", {"capabilities": {}}); p.notify("initialized", {})
        uri = (root / "Demo.java").as_uri()
        p.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": "java",
                                                           "version": 1, "text": "class Demo {}"}})
        p.notify("textDocument/didClose", {"textDocument": {"uri": uri}})
        self.assertIsNone(p.recv(0.4))

    def test_late_push_delivered_after_didopen(self):
        p, root = self.start(
            capabilities={"hoverProvider": True},
            late_push={"filename": "Demo.java", "delay_ms": 30,
                       "diagnostics": [{"range": {"start": {"line": 0, "character": 0},
                                                  "end": {"line": 0, "character": 1}},
                                        "message": "late", "severity": 2}]})
        p.request("initialize", {"capabilities": {}}); p.notify("initialized", {})
        uri = (root / "Demo.java").as_uri()
        p.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": "java",
                                                           "version": 1, "text": "class Demo {}"}})
        msg = p.recv(2.0)
        self.assertIsNotNone(msg)
        self.assertEqual(msg["method"], "textDocument/publishDiagnostics")
        self.assertEqual(msg["params"]["uri"], uri)
        self.assertEqual(msg["params"]["diagnostics"][0]["message"], "late")

    def test_pull_diagnostics(self):
        p, root = self.start(
            capabilities=FULL_CAPABILITIES,
            pull_diagnostics={"Demo.java": [{"range": {"start": {"line": 0, "character": 0},
                                                        "end": {"line": 0, "character": 1}},
                                              "message": "pull", "severity": 3}]})
        p.request("initialize", {"capabilities": {}}); p.notify("initialized", {})
        uri = (root / "Demo.java").as_uri()
        res = p.request("textDocument/diagnostic", {"textDocument": {"uri": uri}})
        self.assertEqual(res["result"]["kind"], "full")
        self.assertEqual(res["result"]["items"][0]["message"], "pull")
