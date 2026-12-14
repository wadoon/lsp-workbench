"""Optional integration test against a real JMLtk LSP server."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _find_jmltk_lsp() -> str | None:
    configured = os.environ.get("JMLTK_LSP")
    if configured:
        candidate = Path(configured)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        return shutil.which(configured)
    return shutil.which("jmltk-lsp")


JMLTK_LSP = _find_jmltk_lsp()


@unittest.skipUnless(
    JMLTK_LSP,
    "jmltk-lsp not available (set JMLTK_LSP or put jmltk-lsp on PATH)",
)
class JmltkIntegrationTest(unittest.TestCase):
    def test_render_example_with_hover_selection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory) / "ws"
            ws.mkdir()
            source = ws / "Example.java"
            source.write_text(
                "public class Example {\n"
                "    /*@ requires capacity > 0; @*/\n"
                "    public Example(int capacity) {}\n"
                "}\n",
                encoding="utf-8",
            )
            out = Path(directory) / "out"
            raw_json = out / "raw.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "lsp_workbench",
                    "render",
                    "--server",
                    "jmltk",
                    "--root",
                    str(ws),
                    "--out",
                    str(out),
                    "--raw-json",
                    str(raw_json),
                    "--select",
                    "textDocument/hover@1:8",
                    str(source),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=120,
                env=os.environ | {"JMLTK_LSP": JMLTK_LSP or ""},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

            raw = json.loads(raw_json.read_text(encoding="utf-8"))
            report = raw["files"][0]
            probe = next(
                probe
                for probe in report["probes"]
                if probe.get("kind") == "position"
                and probe.get("position") == [1, 8]
            )
            hover = probe["results"]["textDocument/hover"]
            self.assertEqual(hover["status"], "ok")
            markdown = hover["result"]["markdown"]
            self.assertIsInstance(markdown, str)
            self.assertIn("## requires clause", markdown)
            self.assertIn(
                "specifies preconditions that must hold before method execution",
                markdown,
            )

            html = (out / "Example.java.html").read_text(encoding="utf-8")
            static_html = html.split('<script id="lsp-data"', 1)[0]
            right_marker = '<section class="column column-right"'
            self.assertIn(right_marker, static_html)
            right_column = static_html[static_html.index(right_marker) :]
            self.assertIn("textDocument/hover", right_column)
            self.assertIn("<h2>requires clause</h2>", right_column)
            self.assertIn(
                "The <code>requires</code> clause specifies preconditions that "
                "must hold before method execution.",
                right_column,
            )
            self.assertIn(
                '<pre><code class="language-java">'
                "//@ requires index &gt;= 0;</code></pre>",
                right_column,
            )

            state_raw = html.split(
                '<script id="lsp-state" type="application/json">', 1
            )[1].split("</script>", 1)[0]
            state = json.loads(state_raw)
            self.assertEqual(state["mode"], "selection")
            self.assertEqual((state["line"], state["character"]), (1, 8))
            self.assertEqual(state["method"], "textDocument/hover")


if __name__ == "__main__":
    unittest.main()
