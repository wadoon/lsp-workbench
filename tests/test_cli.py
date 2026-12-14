"""Tests for the lspwb CLI: servers, render, state selection, screenshots."""

from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest import mock

from tests import fake_lsp
from tests.raw_lsp import write_config

ROOT = Path(__file__).resolve().parents[1]
FAKE_LSP = Path(fake_lsp.__file__).resolve()

CAPS = {"hoverProvider": True, "codeActionProvider": True}
CODE_ACTIONS = [
    {
        "title": "Add fix",
        "kind": "quickfix",
        "command": {"title": "Apply fix", "command": "fake.apply"},
    }
]
FAST = ["--diagnostics-wait-ms", "0", "--registration-wait-ms", "0"]


def _state_json(html: str) -> dict[str, Any]:
    raw = html.split('<script id="lsp-state" type="application/json">', 1)[1].split(
        "</script>", 1
    )[0]
    return json.loads(raw)


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmpdir = Path(self.tmp.name).resolve()
        self.root = self.tmpdir / "ws"
        self.root.mkdir()
        self.demo = self.root / "Demo.java"
        self.demo.write_text("class Demo {\n    int x;\n}\n", encoding="utf-8")
        self.diagnostics = self.root / "Diagnostics.java"
        self.diagnostics.write_text(
            "class Diagnostics {\n    int y;\n}\n", encoding="utf-8"
        )
        self.cfg = self.write_preset()

    # -- helpers ---------------------------------------------------------
    def write_preset(
        self,
        *,
        directory: Path | None = None,
        name: str = "fake",
        command: list[str] | None = None,
        language_id: str = "java",
    ) -> Path:
        target = directory or self.tmpdir
        target.mkdir(parents=True, exist_ok=True)
        path = target / "lsp-workbench.toml"
        cmd = command or [sys.executable, str(FAKE_LSP)]
        path.write_text(
            f"[servers.{name}]\n"
            f"command = {json.dumps(cmd)}\n"
            f'language_id = "{language_id}"\n',
            encoding="utf-8",
        )
        return path

    def make_config(self, *, subdir: str = "cfg", **overrides: Any) -> Path:
        overrides.setdefault("defaults", True)
        overrides.setdefault("capabilities", CAPS)
        overrides.setdefault("responses", {"textDocument/codeAction": CODE_ACTIONS})
        return write_config(self.tmpdir / subdir, self.root, **overrides)

    def fake_env(self, config: Path, **extra: str) -> dict[str, str]:
        env = os.environ.copy()
        env["FAKE_LSP_CONFIG"] = str(config)
        env.pop("CHROME", None)
        env.update(extra)
        return env

    def run_cli(
        self,
        *args: str,
        env: dict[str, str] | None = None,
        cwd: Path = ROOT,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "lsp_workbench", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            env=env,
        )

    def render(
        self,
        *extra: str,
        config: Path | None = None,
        out: Path | None = None,
        env: dict[str, str] | None = None,
        files: list[Path] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        actual_config = config or self.cfg
        actual_out = out or (self.tmpdir / "out")
        fake_cfg = self.make_config(subdir="fake-default")
        merged_env = env if env is not None else self.fake_env(fake_cfg)
        args = [
            "render",
            "--server",
            "fake",
            "--root",
            str(self.root),
            "--out",
            str(actual_out),
            "--config",
            str(actual_config),
            *FAST,
            *extra,
        ]
        for path in files if files is not None else [self.demo]:
            args.append(str(path))
        return self.run_cli(*args, env=merged_env)

    # -- servers ---------------------------------------------------------
    def test_servers_lists_presets(self) -> None:
        proc = self.run_cli("servers")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("jmltk", proc.stdout)
        self.assertIn("jmltk-lsp", proc.stdout)
        self.assertIn("jmltk\t", proc.stdout)
        self.assertEqual(proc.stderr, "")

        proc = self.run_cli("servers", "--config", str(self.cfg))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.splitlines()
        names = [line.split("\t", 1)[0] for line in lines]
        self.assertEqual(names, sorted(names))
        self.assertIn("fake", names)
        self.assertIn("jmltk", names)
        fake_line = next(line for line in lines if line.startswith("fake\t"))
        self.assertIn(str(FAKE_LSP), fake_line)

    def test_servers_config_error(self) -> None:
        bad = self.tmpdir / "bad.toml"
        bad.write_text("[servers.fake]\nlanguage_id = 'java'\n", encoding="utf-8")
        proc = self.run_cli("servers", "--config", str(bad))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.strip())

        proc = self.run_cli("servers", "--config", str(self.tmpdir / "missing.toml"))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")

    # -- render basic output --------------------------------------------
    def test_render_writes_html_and_raw_json(self) -> None:
        config = self.make_config()
        out1 = self.tmpdir / "out1"
        raw1 = self.tmpdir / "reports" / "raw1.json"
        proc = self.render(
            "--raw-json",
            str(raw1),
            config=self.cfg,
            out=out1,
            env=self.fake_env(config),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("rendered 1 file", proc.stderr)
        self.assertIn("ok=", proc.stderr)
        self.assertIn("error=", proc.stderr)
        self.assertIn("timeout=", proc.stderr)
        self.assertIn("not_advertised=", proc.stderr)
        html_path = out1 / "Demo.java.html"
        self.assertTrue(html_path.exists())
        html = html_path.read_text(encoding="utf-8")
        for marker in ("column-left", "column-middle", "column-right", "lsp-data"):
            self.assertIn(marker, html)
        self.assertNotIn(str(self.root), html)
        self.assertTrue(raw1.exists())
        raw_text1 = raw1.read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), raw_text1)
        data = json.loads(raw_text1)
        self.assertEqual(len(data["files"]), 1)
        self.assertEqual(data["files"][0]["path"], "Demo.java")
        self.assertEqual(data["files"][0]["text"], self.demo.read_text())

        out2 = self.tmpdir / "out2"
        raw2 = self.tmpdir / "raw2.json"
        proc2 = self.render(
            "--raw-json",
            str(raw2),
            config=self.cfg,
            out=out2,
            env=self.fake_env(config),
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertEqual(raw2.read_text(encoding="utf-8"), raw_text1)
        self.assertEqual(
            (out2 / "Demo.java.html").read_text(encoding="utf-8"), html
        )

    def test_render_multiple_files_nested_output(self) -> None:
        config = self.make_config()
        nested = self.root / "src" / "Nested.java"
        nested.parent.mkdir()
        nested.write_text("class Nested {}\n", encoding="utf-8")
        out = self.tmpdir / "out-multi"
        raw = self.tmpdir / "raw-multi.json"
        proc = self.render(
            "--raw-json",
            str(raw),
            config=self.cfg,
            out=out,
            env=self.fake_env(config),
            files=[self.demo, nested, self.diagnostics],
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("rendered 3 file", proc.stderr)
        for rel in ("Demo.java", "src/Nested.java", "Diagnostics.java"):
            self.assertTrue((out / f"{rel}.html").exists(), rel)
        data = json.loads(raw.read_text(encoding="utf-8"))
        self.assertEqual(
            [entry["path"] for entry in data["files"]],
            ["Demo.java", "src/Nested.java", "Diagnostics.java"],
        )

    # -- state selection -------------------------------------------------
    def test_state_flags_baked(self) -> None:
        config = self.make_config()
        env = self.fake_env(config)

        out = self.tmpdir / "out-all"
        proc = self.render("--show-all", config=self.cfg, out=out, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (out / "Demo.java.html").read_text(encoding="utf-8")
        self.assertIn('data-state="all"', html)
        self.assertEqual(_state_json(html)["mode"], "all")

        out = self.tmpdir / "out-select"
        proc = self.render(
            "--select",
            "textDocument/hover@0:6",
            config=self.cfg,
            out=out,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (out / "Demo.java.html").read_text(encoding="utf-8")
        self.assertIn('data-state="selection"', html)
        state = _state_json(html)
        self.assertEqual(state["mode"], "selection")
        self.assertEqual((state["line"], state["character"]), (0, 6))
        self.assertEqual(state["method"], "textDocument/hover")
        self.assertIsNone(state["action"])
        self.assertIn("hover", html)

        out = self.tmpdir / "out-position"
        proc = self.render(
            "--position",
            "0:6",
            "--method",
            "textDocument/hover",
            config=self.cfg,
            out=out,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (out / "Demo.java.html").read_text(encoding="utf-8")
        state = _state_json(html)
        self.assertEqual((state["line"], state["character"]), (0, 6))
        self.assertEqual(state["method"], "textDocument/hover")

        out = self.tmpdir / "out-action-index"
        proc = self.render(
            "--action",
            "0",
            "--action-at",
            "0:6",
            config=self.cfg,
            out=out,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (out / "Demo.java.html").read_text(encoding="utf-8")
        self.assertIn('data-state="selection"', html)
        state = _state_json(html)
        self.assertEqual((state["line"], state["character"]), (0, 6))
        self.assertEqual(state["action"], 0)
        self.assertIn("Selected code action", html)
        self.assertIn("Add fix", html)
        self.assertIn('data-action-index="0"', html)

        out = self.tmpdir / "out-action-title"
        proc = self.render(
            "--action",
            "Add fix",
            "--action-at",
            "0:6",
            config=self.cfg,
            out=out,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (out / "Demo.java.html").read_text(encoding="utf-8")
        state = _state_json(html)
        self.assertEqual(state["action"], 0)
        self.assertIn("Selected code action", html)
        self.assertIn("Add fix", html)

        out = self.tmpdir / "out-action-position"
        proc = self.render(
            "--action",
            "Add fix",
            "--position",
            "0:6",
            config=self.cfg,
            out=out,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        html = (out / "Demo.java.html").read_text(encoding="utf-8")
        state = _state_json(html)
        self.assertEqual((state["line"], state["character"]), (0, 6))
        self.assertEqual(state["action"], 0)

    def test_state_flag_errors_exit_2(self) -> None:
        # All of these should be rejected before starting the server.
        cases = [
            ["--show-all", "--select", "textDocument/hover@0:6"],
            ["--show-all", "--position", "0:6", "--method", "textDocument/hover"],
            ["--show-all", "--method", "textDocument/hover"],
            ["--show-all", "--action", "0", "--action-at", "0:6"],
            ["--show-all", "--action-at", "0:6"],
            ["--show-all", "--action", "Add fix"],
            ["--action", "0"],
            ["--action-at", "0:6"],
            ["--position", "0:6"],
            ["--method", "textDocument/hover"],
            ["--select", "textDocument/hover"],
            ["--select", "textDocument/hover@a:b"],
            ["--select", "textDocument/hover@0:-1"],
            ["--position", "-1:2", "--method", "textDocument/hover"],
            ["--action=-1", "--action-at", "0:6"],
            ["--action", "0", "--action-at", "bad"],
            ["--select", "textDocument/hover@0:6", "--method", "x"],
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                out = self.tmpdir / "out-err"
                proc = self.render(*extra, out=out, env=self.fake_env(self.make_config(subdir="cfg-err")))
                self.assertEqual(proc.returncode, 2, (extra, proc.stderr))
                self.assertEqual(proc.stdout, "")
                self.assertTrue(proc.stderr.strip())

    def test_unmatched_action_title_exits_2(self) -> None:
        config = self.make_config()
        proc = self.render(
            "--action",
            "No such action",
            "--action-at",
            "0:6",
            env=self.fake_env(config),
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.strip())

    # -- CLI validation and exit codes ----------------------------------
    def test_usage_errors_exit_2(self) -> None:
        config = self.make_config()
        env = self.fake_env(config)

        outside = self.tmpdir / "Outside.java"
        outside.write_text("class Outside {}\n", encoding="utf-8")
        missing = self.root / "Missing.java"
        cases: list[tuple[list[str], int]] = [
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    str(outside),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    str(missing),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "nope",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    "--concurrency",
                    "0",
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    "--max-probes",
                    "-1",
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    "--timeout",
                    "0",
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    "--viewport",
                    "abc",
                    "--screenshot",
                    str(self.tmpdir / "x.png"),
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    "--init-options",
                    "not json",
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    "--init-options",
                    "[1, 2]",
                    str(self.demo),
                ],
                2,
            ),
            (
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "o"),
                    "--config",
                    str(self.cfg),
                    "--settings",
                    "[]",
                    str(self.demo),
                ],
                2,
            ),
        ]
        for argv, code in cases:
            with self.subTest(argv=argv):
                proc = self.run_cli(*argv, env=env)
                self.assertEqual(proc.returncode, code, proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertTrue(proc.stderr.strip())

    def test_no_files_exit_4(self) -> None:
        config = self.make_config()
        proc = self.render(env=self.fake_env(config), files=[])
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(proc.stdout, "")
        self.assertIn("no files matched", proc.stderr.lower())

        # Zero positional files wins even without --server/--config.
        proc = self.run_cli("render")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(proc.stdout, "")
        self.assertIn("no files matched", proc.stderr.lower())

    def test_help_exits_0(self) -> None:
        for argv, marker in (
            (["--help"], "render"),
            (["render", "--help"], "--screenshot"),
            (["servers", "--help"], "--config"),
        ):
            with self.subTest(argv=argv):
                proc = self.run_cli(*argv)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn(marker, proc.stdout)
                self.assertEqual(proc.stderr, "")

    def test_default_config_resolution(self) -> None:
        project = self.tmpdir / "project"
        project.mkdir()
        self.write_preset(directory=project)
        proc = self.run_cli("servers", cwd=project)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("fake\t", proc.stdout)

        config = self.make_config(subdir="cfg-default")
        out = self.tmpdir / "out-default-config"
        proc = self.run_cli(
            "render",
            "--server",
            "fake",
            "--root",
            str(self.root),
            "--out",
            str(out),
            *FAST,
            str(self.demo),
            cwd=project,
            env=self.fake_env(config),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((out / "Demo.java.html").exists())

    def test_missing_server_command_exit_3(self) -> None:
        proc = self.run_cli(
            "render",
            "--server-cmd",
            "/nonexistent/lsp-workbench-server-xyz",
            "--language-id",
            "java",
            "--root",
            str(self.root),
            "--out",
            str(self.tmpdir / "out-missing"),
            *FAST,
            str(self.demo),
        )
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.strip())

    def test_server_crash_writes_partial_and_exits_3(self) -> None:
        config = self.make_config(
            subdir="cfg-crash",
            capabilities={"hoverProvider": True},
            crash_on="textDocument/hover",
        )
        out = self.tmpdir / "out-crash"
        raw = self.tmpdir / "raw-crash.json"
        proc = self.render(
            "--raw-json",
            str(raw),
            "--timeout",
            "2",
            config=self.cfg,
            out=out,
            env=self.fake_env(config),
            files=[self.demo, self.diagnostics],
        )
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertTrue((out / "Demo.java.html").exists())
        self.assertTrue(raw.exists())
        data = json.loads(raw.read_text(encoding="utf-8"))
        self.assertEqual([entry["path"] for entry in data["files"]], ["Demo.java"])
        self.assertFalse((out / "Diagnostics.java.html").exists())

    # -- options / language id ------------------------------------------
    def test_init_options_and_language_id_forwarded(self) -> None:
        log = self.tmpdir / "requests.jsonl"
        config = self.make_config(
            subdir="cfg-log",
            capabilities={"hoverProvider": True},
            request_log=str(log),
        )
        proc = self.render(
            "--init-options",
            '{"trace": "verbose"}',
            "--language-id",
            "kotlin",
            env=self.fake_env(config),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        entries = [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        initialize = next(e for e in entries if e["method"] == "initialize")
        self.assertEqual(
            initialize["params"].get("initializationOptions"), {"trace": "verbose"}
        )
        did_open = next(
            e for e in entries if e["method"] == "textDocument/didOpen"
        )
        self.assertEqual(did_open["params"]["textDocument"]["languageId"], "kotlin")

    # -- screenshots -----------------------------------------------------
    def make_fake_chrome(
        self, name: str = "chrome", *, argv_log: Path, png: Path | None = None
    ) -> Path:
        path = self.tmpdir / "bin" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        body = (
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$@\" > {shlex.quote(str(argv_log))}\n"
            "for arg in \"$@\"; do\n"
            "  case \"$arg\" in\n"
            "    --screenshot=*)\n"
            "      p=\"${arg#--screenshot=}\"\n"
            "      : > \"$p\"\n"
            "      ;;\n"
            "  esac\n"
            "done\n"
            "exit 0\n"
        )
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_screenshot_invokes_chrome(self) -> None:
        config = self.make_config()
        env = self.fake_env(config)
        argv_log = self.tmpdir / "chrome-argv.txt"
        chrome = self.make_fake_chrome(argv_log=argv_log)
        png = self.tmpdir / "shots" / "demo.png"
        proc = self.render(
            "--screenshot",
            str(png),
            "--chrome",
            str(chrome),
            "--viewport",
            "800x600",
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(png.exists())
        argv = argv_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("--headless=new", argv)
        self.assertIn("--disable-gpu", argv)
        self.assertIn("--hide-scrollbars", argv)
        self.assertIn("--window-size=800,600", argv)
        self.assertIn(f"--screenshot={png}", argv)
        page_args = [arg for arg in argv if arg.startswith("file://")]
        self.assertEqual(len(page_args), 1)
        self.assertTrue(page_args[0].endswith("Demo.java.html"))

        # default viewport
        argv_log2 = self.tmpdir / "chrome-argv2.txt"
        chrome2 = self.make_fake_chrome("chrome2", argv_log=argv_log2)
        png2 = self.tmpdir / "shots" / "demo2.png"
        proc2 = self.render(
            "--screenshot",
            str(png2),
            "--chrome",
            str(chrome2),
            env=env,
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertTrue(png2.exists())
        argv2 = argv_log2.read_text(encoding="utf-8").splitlines()
        self.assertIn("--window-size=1440,900", argv2)

    def test_screenshot_errors(self) -> None:
        config = self.make_config()
        env = self.fake_env(config)
        argv_log = self.tmpdir / "argv.txt"
        chrome = self.make_fake_chrome(argv_log=argv_log)
        png = self.tmpdir / "shot.png"

        # multiple input files -> 2
        proc = self.render(
            "--screenshot",
            str(png),
            "--chrome",
            str(chrome),
            env=env,
            files=[self.demo, self.diagnostics],
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertFalse(png.exists())

        # explicit chrome path missing/non-executable -> 5
        proc = self.run_cli(
            "render",
            "--server",
            "fake",
            "--root",
            str(self.root),
            "--out",
            str(self.tmpdir / "out-shot-missing"),
            "--config",
            str(self.cfg),
            "--screenshot",
            str(png),
            "--chrome",
            "/nonexistent/chrome",
            *FAST,
            str(self.demo),
            env=env,
        )
        self.assertEqual(proc.returncode, 5)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.strip())

        # no chrome on PATH and no CHROME env -> 5
        empty_bin = self.tmpdir / "empty-bin"
        empty_bin.mkdir()
        no_chrome_env = dict(env)
        no_chrome_env["PATH"] = str(empty_bin)
        no_chrome_env.pop("CHROME", None)
        proc = self.run_cli(
            "render",
            "--server",
            "fake",
            "--root",
            str(self.root),
            "--out",
            str(self.tmpdir / "out-shot-nochrome"),
            "--config",
            str(self.cfg),
            "--screenshot",
            str(png),
            *FAST,
            str(self.demo),
            env=no_chrome_env,
        )
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertEqual(proc.stdout, "")

        # chrome fails after creating a partial PNG -> 5 and cleanup
        failing = self.tmpdir / "bin" / "failing-chrome"
        failing.write_text(
            "#!/bin/sh\n"
            "for arg in \"$@\"; do\n"
            "  case \"$arg\" in\n"
            "    --screenshot=*)\n"
            "      p=\"${arg#--screenshot=}\"\n"
            "      printf 'partial' > \"$p\"\n"
            "      ;;\n"
            "  esac\n"
            "done\n"
            "exit 7\n",
            encoding="utf-8",
        )
        failing.chmod(0o755)
        proc = self.run_cli(
            "render",
            "--server",
            "fake",
            "--root",
            str(self.root),
            "--out",
            str(self.tmpdir / "out-shot-fail"),
            "--config",
            str(self.cfg),
            "--screenshot",
            str(self.tmpdir / "fail.png"),
            "--chrome",
            str(failing),
            *FAST,
            str(self.demo),
            env=env,
        )
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertFalse((self.tmpdir / "fail.png").exists())

    # -- screenshot helper timeout / freshness --------------------------
    def test_take_screenshot_timeout_and_stale_png(self) -> None:
        from lsp_workbench.cli import take_screenshot

        html = self.tmpdir / "page.html"
        html.write_text("<html></html>", encoding="utf-8")
        bin_dir = self.tmpdir / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)

        slow = bin_dir / "slow-chrome"
        slow.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
        slow.chmod(0o755)
        png = self.tmpdir / "timeout.png"
        png.write_text("stale", encoding="utf-8")
        started = time.monotonic()
        with self.assertRaises(RuntimeError):
            take_screenshot(html, png, str(slow), "100x100", timeout=0.1)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertFalse(png.exists())

        noop = bin_dir / "noop-chrome"
        noop.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        noop.chmod(0o755)
        stale = self.tmpdir / "stale.png"
        stale.write_text("old screenshot", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            take_screenshot(html, stale, str(noop), "100x100", timeout=2.0)
        self.assertFalse(stale.exists())

        partial_fail = bin_dir / "partial-fail-chrome"
        partial_fail.write_text(
            "#!/bin/sh\n"
            "for arg in \"$@\"; do\n"
            "  case \"$arg\" in\n"
            "    --screenshot=*)\n"
            "      p=\"${arg#--screenshot=}\"\n"
            "      printf 'partial' > \"$p\"\n"
            "      ;;\n"
            "  esac\n"
            "done\n"
            "exit 7\n",
            encoding="utf-8",
        )
        partial_fail.chmod(0o755)
        fail_png = self.tmpdir / "partial-fail.png"
        with self.assertRaises(RuntimeError):
            take_screenshot(html, fail_png, str(partial_fail), "100x100", timeout=2.0)
        self.assertFalse(fail_png.exists())

        partial_timeout = bin_dir / "partial-timeout-chrome"
        partial_timeout.write_text(
            "#!/bin/sh\n"
            "for arg in \"$@\"; do\n"
            "  case \"$arg\" in\n"
            "    --screenshot=*)\n"
            "      p=\"${arg#--screenshot=}\"\n"
            "      printf 'partial' > \"$p\"\n"
            "      ;;\n"
            "  esac\n"
            "done\n"
            "exec sleep 5\n",
            encoding="utf-8",
        )
        partial_timeout.chmod(0o755)
        timeout_png = self.tmpdir / "partial-timeout.png"
        with self.assertRaises(RuntimeError):
            take_screenshot(html, timeout_png, str(partial_timeout), "100x100", timeout=0.1)
        self.assertFalse(timeout_png.exists())

    def test_cmd_render_output_guards_and_timeout_exit_5(self) -> None:
        from lsp_workbench import cli
        from lsp_workbench.sweep import SweepOutput

        parser = cli.build_parser()

        def args_for(*extra: str) -> Any:
            return parser.parse_args(
                [
                    "render",
                    "--server",
                    "fake",
                    "--root",
                    str(self.root),
                    "--out",
                    str(self.tmpdir / "out-guard"),
                    "--config",
                    str(self.cfg),
                    *FAST,
                    *extra,
                    str(self.demo),
                ]
            )

        def run_with(output: SweepOutput, *extra: str) -> tuple[int, str]:
            stderr = io.StringIO()
            with mock.patch.object(
                cli, "_run_session", new=mock.AsyncMock(return_value=output)
            ):
                with redirect_stderr(stderr):
                    code = cli._cmd_render(args_for(*extra))
            return code, stderr.getvalue()

        code, err = run_with(SweepOutput(files=[], server_failed=True))
        self.assertEqual(code, 3)
        self.assertTrue(err.strip())
        code, err = run_with(SweepOutput(files=[], server_failed=False))
        self.assertEqual(code, 2)
        self.assertTrue(err.strip())

        argv_log = self.tmpdir / "guard-argv.txt"
        chrome = self.make_fake_chrome("guard-chrome", argv_log=argv_log)
        png = self.tmpdir / "guard.png"
        code, err = run_with(
            SweepOutput(files=[], server_failed=False),
            "--screenshot",
            str(png),
            "--chrome",
            str(chrome),
        )
        self.assertEqual(code, 5)
        self.assertTrue(err.strip())

        malformed = SweepOutput(
            files=[{"text": "class Demo {}"}], server_failed=False
        )
        code, err = run_with(malformed)
        self.assertEqual(code, 2)
        self.assertTrue(err.strip())
        code, err = run_with(
            malformed,
            "--screenshot",
            str(png),
            "--chrome",
            str(chrome),
        )
        self.assertEqual(code, 5)
        self.assertTrue(err.strip())
        code, err = run_with(
            SweepOutput(
                files=[{"text": "class Demo {}"}], server_failed=True
            )
        )
        self.assertEqual(code, 3)
        self.assertTrue(err.strip())

        slow = self.tmpdir / "bin" / "slow-cli-chrome"
        slow.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
        slow.chmod(0o755)
        report = {
            "path": "Demo.java",
            "text": "class Demo {}",
            "probes": [],
            "summary": {},
        }
        timeout_png = self.tmpdir / "timeout-cli.png"
        stderr = io.StringIO()
        with mock.patch.object(
            cli,
            "_run_session",
            new=mock.AsyncMock(
                return_value=SweepOutput(files=[report], server_failed=False)
            ),
        ), mock.patch.object(cli, "SCREENSHOT_TIMEOUT", 0.1):
            with redirect_stderr(stderr):
                code = cli._cmd_render(
                    args_for(
                        "--screenshot",
                        str(timeout_png),
                        "--chrome",
                        str(slow),
                        "--viewport",
                        "100x100",
                    )
                )
        self.assertEqual(code, 5)
        self.assertIn("screenshot failed", stderr.getvalue())
        self.assertFalse(timeout_png.exists())

    # -- direct helper API ----------------------------------------------
    def test_public_helpers(self) -> None:
        from lsp_workbench.cli import (
            build_parser,
            find_chrome,
            parse_position,
            parse_state,
        )

        self.assertEqual(parse_position("0:0"), (0, 0))
        self.assertEqual(parse_position("12:34"), (12, 34))
        for bad in ("", "1", "1:2:3", "-1:2", "1:-2", "a:b", " 1:2"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_position(bad)

        self.assertIsNone(find_chrome("/nonexistent/chrome-binary"))

        fallback_bin = self.tmpdir / "fallback-bin"
        fallback_bin.mkdir()
        chromium = fallback_bin / "chromium"
        chromium.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        chromium.chmod(0o755)
        with mock.patch.dict(
            os.environ,
            {"PATH": str(fallback_bin), "CHROME": "/nonexistent/env-chrome"},
            clear=False,
        ):
            self.assertEqual(find_chrome(None), str(chromium))

        parser = build_parser()
        args = parser.parse_args(
            [
                "render",
                "--server",
                "x",
                "--select",
                "textDocument/hover@1:2",
                "A.java",
            ]
        )
        self.assertEqual(
            parse_state(args),
            {
                "mode": "selection",
                "line": 1,
                "character": 2,
                "method": "textDocument/hover",
                "action": None,
            },
        )
        args = parser.parse_args(
            ["render", "--server", "x", "--show-all", "A.java"]
        )
        self.assertEqual(parse_state(args), {"mode": "all"})
        args = parser.parse_args(["render", "--server", "x", "A.java"])
        self.assertIsNone(parse_state(args))


if __name__ == "__main__":
    unittest.main()
