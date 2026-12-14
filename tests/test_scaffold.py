import pathlib, subprocess, sys, tempfile, tomllib, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

class ScaffoldTest(unittest.TestCase):
    def test_pyproject_metadata(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text())
        project = data["project"]
        self.assertEqual(project["name"], "lsp-workbench")
        self.assertEqual(project["requires-python"], ">=3.14")
        self.assertEqual(project["dependencies"], ["pygls>=3,<4"])
        self.assertIn("GPL-3.0-or-later", str(project))
        self.assertEqual(project["scripts"]["lspwb"], "lsp_workbench.cli:main")

    def test_module_without_args_prints_usage_and_exits_2(self):
        proc = subprocess.run([sys.executable, "-m", "lsp_workbench"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage", proc.stderr.lower())

    def test_help_exits_0(self):
        proc = subprocess.run([sys.executable, "-m", "lsp_workbench", "--help"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("servers", proc.stdout)
        self.assertIn("render", proc.stdout)
