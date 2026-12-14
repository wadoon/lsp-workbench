import tempfile, unittest
from pathlib import Path
from lsp_workbench.config import (BUILTIN_SERVERS, ConfigError, detect_root,
                                   load_presets, resolve_server)

class ConfigTest(unittest.TestCase):
    def test_builtin_jmltk_and_env_override(self):
        self.assertIn("jmltk", BUILTIN_SERVERS)
        presets = load_presets(None)
        p = resolve_server("jmltk", None, None, presets, env={"JMLTK_LSP": "/opt/jmltk-lsp"})
        self.assertEqual(p.command, ("/opt/jmltk-lsp", "--stdio"))
        self.assertEqual(p.language_id, "java")
        p = resolve_server("jmltk", None, None, presets, env={})
        self.assertEqual(p.command[0], "jmltk-lsp")

    def test_toml_custom_server_merges_over_builtins(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "lsp-workbench.toml"
            cfg.write_text('''
[servers.fake]
command = ["python3", "/tmp/fake.py", "--stdio"]
language_id = "java"
extensions = [".java"]
root_markers = [".git"]
initialization_options = { a = 1 }
settings = { lint = true }
''')
            presets = load_presets(cfg)
            self.assertIn("jmltk", presets)
            fake = presets["fake"]
            self.assertEqual(fake.command, ("python3", "/tmp/fake.py", "--stdio"))
            self.assertEqual(fake.language_id, "java")
            self.assertEqual(fake.initialization_options, {"a": 1})
            self.assertEqual(fake.settings, {"lint": True})

    def test_invalid_config_is_config_error(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "bad.toml"
            cfg.write_text("[servers.x]\nlanguage_id = \"java\"\n")  # no command
            with self.assertRaises(ConfigError):
                load_presets(cfg)

    def test_adhoc_server_and_errors(self):
        presets = load_presets(None)
        p = resolve_server(None, "python3 fake.py --stdio", "java", presets)
        self.assertEqual(p.command, ("python3", "fake.py", "--stdio"))
        self.assertEqual(p.name, "custom")
        p = resolve_server(None, "python3 fake.py", None, presets)
        self.assertEqual(p.language_id, "plaintext")
        with self.assertRaises(ConfigError):
            resolve_server("jmltk", "other", None, presets)
        with self.assertRaises(ConfigError):
            resolve_server("missing", None, None, presets)

    def test_detect_root_walks_up_to_marker(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "proj"; sub = root / "src" / "a"
            sub.mkdir(parents=True); (root / "jmlproject.json").write_text("{}")
            f = sub / "Demo.java"; f.write_text("class Demo {}")
            preset = BUILTIN_SERVERS["jmltk"]
            self.assertEqual(detect_root(f, preset), root)

    def test_validation_rejects_bad_server_fields(self):
        cases = [
            '[servers.x]\ncommand = []\nlanguage_id = "java"\n',
            '[servers.x]\ncommand = ["srv"]\nlanguage_id = ""\n',
            '[servers.x]\ncommand = "srv"\nlanguage_id = "java"\n',
            '[servers.x]\ncommand = ["srv"]\nlanguage_id = 3\n',
            '[servers.x]\ncommand = ["srv"]\nlanguage_id = "java"\nextensions = ".java"\n',
            '[servers.x]\ncommand = ["srv"]\nlanguage_id = "java"\nsettings = []\n',
        ]
        for text in cases:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as d:
                cfg = Path(d) / "bad.toml"
                cfg.write_text(text)
                with self.assertRaises(ConfigError):
                    load_presets(cfg)

    def test_missing_and_malformed_config_is_config_error(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ConfigError):
                load_presets(Path(d) / "does-not-exist.toml")
            cfg = Path(d) / "malformed.toml"
            cfg.write_text("not = [valid")
            with self.assertRaises(ConfigError):
                load_presets(cfg)
            cfg.write_text("[servers]\nx = 1\n")
            with self.assertRaises(ConfigError):
                load_presets(cfg)

    def test_resolve_requires_name_or_server_cmd(self):
        presets = load_presets(None)
        with self.assertRaises(ConfigError):
            resolve_server(None, None, None, presets)
        with self.assertRaises(ConfigError):
            resolve_server(None, "", None, presets)
        with self.assertRaises(ConfigError):
            resolve_server(None, 'python3 "unclosed', None, presets)

    def test_language_id_override_and_adhoc_default(self):
        presets = load_presets(None)
        p = resolve_server("jmltk", None, "kotlin", presets)
        self.assertEqual(p.language_id, "kotlin")
        self.assertEqual(p.name, "jmltk")
        self.assertEqual(p.extensions, (".java", ".jml"))
        self.assertEqual(p.root_markers, ("jmlproject.json", ".git"))

    def test_detect_root_falls_back_to_resolved_parent(self):
        with tempfile.TemporaryDirectory() as d:
            sub = Path(d) / "src"
            sub.mkdir()
            f = sub / "Demo.java"
            f.write_text("class Demo {}")
            preset = BUILTIN_SERVERS["jmltk"]
            self.assertEqual(detect_root(f, preset), sub.resolve())
