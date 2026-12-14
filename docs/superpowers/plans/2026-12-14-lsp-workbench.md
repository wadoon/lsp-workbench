# LSP Workbench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `lspwb`, a server-agnostic LSP testing bench that runs configured language servers over stdio, performs an exhaustive capability-gated request sweep, and writes one standalone three-column HTML report per source file with baked CLI state for deterministic screenshots.

**Architecture:** A flat Python 3.14 package. `pygls` provides the stdio JSON-RPC client on an asyncio loop; a regex scan yields word/number probe atoms (UTF-16 positions via `lsprotocol` types); a method registry gates requests by the frozen capability snapshot (plus dynamic registration overlay); the sweep normalizes and path-scrubs results into a JSON dataset; a server-side renderer emits HTML/CSS/JS with inline decorations and baked state. No HTTP server, no Pygments.

**Tech Stack:** Python 3.14, `pygls` 3.x (`lsprotocol`, `cattrs`, `attrs` transitively), standard library (`unittest`, `tomllib`, `argparse`, `asyncio`, `json`, `html`), optional headless Chrome for screenshots, GPL-3.0-or-later.

**Spec:** `docs/superpowers/specs/2026-12-14-lsp-workbench-design.md`

## Global Constraints

- `requires-python = ">=3.14"`; only runtime dependency `pygls>=3,<4`; no Pygments; license `GPL-3.0-or-later`.
- Flat package `lsp_workbench/` runnable with `python -m lsp_workbench`; console script `lspwb = lsp_workbench.cli:main`.
- Dev environment: `.venv/` created with `python3 -m venv .venv`; install with `.venv/bin/pip install -e .`.
- Tests are stdlib `unittest`, run from the repo root with `.venv/bin/python -m unittest ...`.
- No HTTP server anywhere; static files only; `--screenshot` loads `file://` URLs in headless Chrome.
- LSP positions are UTF-16 code units, 0-based lines, exclusive range ends; our own metadata and ordering are deterministic (no timings, timestamps, run ids, random ids, or temp paths in HTML/`--raw-json`).
- Workspace-root absolute paths are scrubbed from server-derived text/data before storage or rendering; source text and snippets are shown verbatim.
- Edits and commands are previewed, never applied; `workspace/executeCommand` is never sent; inputs must be under `--root`; external files are not read unless `--external-snippets` is passed.
- Highlighting comes only from server semantic tokens; no bundled highlighter.
- Fixed light theme; no external assets/network at runtime.
- Commit after every task; conventional commits `feat:`, `test:`, `docs:` prefixes.

## Review Focus

These inputs/failure modes are most likely to bite a user; each has a test in the owning task.

1. **Non-BMP characters and CRLF in source**: LSP range/semantic-token/decorations must line up with the right characters, and probe positions must convert to UTF-16 columns (Task 2, Task 3, Task 9, Task 12).
2. **Hostile or empty server payloads**: hover/diagnostic Markdown containing raw HTML/scripts, `javascript:` links, null/empty results — rendered safely and still readable (Task 9, Task 11, Task 12).
3. **Server errors, hangs, or crashes mid-sweep**: timeouts cancel the request, JSON-RPC errors and process death are recorded, remaining work is marked failed, the partial report is still written (Task 8, Task 10, Task 13).
4. **Absolute workspace paths inside server messages, URIs, and edits**: scrubbed consistently from HTML and `--raw-json`, while outside-workspace paths stay unchanged and unread (Task 4, Task 9, Task 10, Task 13).
5. **Cap reached on a big file (`--max-probes N`)**: the first N atoms bound every atom-derived probe, truncation is marked deterministically, and the report states totals (Task 5, Task 10, Task 12).

---

### Task 1: Project scaffold, virtualenv, CLI entry point

**Files:**
- Create: `pyproject.toml`, `LICENSE`, `.gitignore`, `README.md`, `lsp_workbench/__init__.py`, `lsp_workbench/__main__.py`, `lsp_workbench/cli.py`, `tests/__init__.py`, `tests/test_scaffold.py`

**Interfaces:**
- Produces: `lsp_workbench.__version__ = "0.1.0"`; `lsp_workbench.cli.main(argv: list[str] | None = None) -> int` with argparse subcommands `servers` and `render` (handlers added later).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_scaffold.py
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
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_scaffold -v` (or `python3 -m unittest ...` before the venv exists)
Expected: FAIL — `pyproject.toml` / module missing.

- [ ] **Step 3: Create the scaffold and install the venv**

- `.gitignore`: `.venv/`, `__pycache__/`, `*.pyc`, `*.egg-info/`, `build/`, `dist/`, `lsp-report/`.
- `LICENSE`: copy `/usr/share/common-licenses/GPL-3`.
- `pyproject.toml`:

```toml
[build-system]
requires = ["setuptools>=77"]
build-backend = "setuptools.build_meta"

[project]
name = "lsp-workbench"
version = "0.1.0"
description = "Exhaustive LSP test bench with three-column HTML reports"
requires-python = ">=3.14"
license = "GPL-3.0-or-later"
dependencies = ["pygls>=3,<4"]

[project.scripts]
lspwb = "lsp_workbench.cli:main"

[tool.setuptools.packages.find]
include = ["lsp_workbench*"]

[tool.setuptools.package-data]
lsp_workbench = ["assets/*.css", "assets/*.js"]
```

- `README.md`: title, one paragraph summary, `python -m lsp_workbench`, `.venv` setup (expanded in Task 14).
- `lsp_workbench/__init__.py`: `__version__ = "0.1.0"`.
- `lsp_workbench/__main__.py`: `from .cli import main; raise SystemExit(main())`.
- `lsp_workbench/cli.py`: `def main(argv: list[str] | None = None) -> int` using `argparse.ArgumentParser(prog="lspwb")` with subparsers `servers` and `render` (placeholder handlers `lambda _: 0`); no arguments → `parser.print_usage(sys.stderr); return 2`.
- Run `python3 -m venv .venv && .venv/bin/pip install -e .` and verify `.venv/bin/python -c "import pygls; print(pygls.__version__)"`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_scaffold -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml LICENSE .gitignore README.md lsp_workbench tests/__init__.py tests/test_scaffold.py
git commit -m "feat: scaffold lsp-workbench package and CLI entry point"
```

---

### Task 2: UTF-16 line index (`text.py`)

**Files:**
- Create: `lsp_workbench/text.py`, `tests/test_text.py`

**Interfaces:**
- Produces:
  - `class LineIndex`: `from_text(cls, text: str) -> LineIndex`, `offset_to_position(offset: int) -> Position`, `position_to_offset(position: Position) -> int`, `offsets_to_range(start: int, end: int) -> Range`, `range_offsets(r: Range) -> tuple[int, int]`, `line_text(line: int) -> str`, `line_offset(line: int) -> int`, `line_count` property.
- Uses `lsprotocol.types.Position`, `lsprotocol.types.Range`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_text.py
import unittest
from lsprotocol.types import Position, Range
from lsp_workbench.text import LineIndex

class TextTest(unittest.TestCase):
    def test_ascii_roundtrip(self):
        idx = LineIndex.from_text("abc\ndef\n")
        self.assertEqual(idx.offset_to_position(0), Position(0, 0))
        self.assertEqual(idx.offset_to_position(4), Position(1, 0))
        self.assertEqual(idx.position_to_offset(Position(1, 2)), 6)
        self.assertEqual(idx.offset_to_position(8), Position(2, 0))
        self.assertEqual(idx.line_count, 3)

    def test_crlf_excludes_cr_from_content(self):
        idx = LineIndex.from_text("a\r\nb")
        self.assertEqual(idx.line_text(0), "a")
        self.assertEqual(idx.line_offset(1), 3)
        self.assertEqual(idx.offset_to_position(3), Position(1, 0))
        self.assertEqual(idx.position_to_offset(Position(0, 1)), 1)
        self.assertEqual(idx.position_to_offset(Position(0, 2)), 1)  # clamps to line end

    def test_utf16_surrogate_pairs(self):
        idx = LineIndex.from_text("x😀y")
        self.assertEqual(idx.offset_to_position(1), Position(0, 1))
        self.assertEqual(idx.offset_to_position(2), Position(0, 3))
        self.assertEqual(idx.position_to_offset(Position(0, 3)), 2)
        self.assertEqual(idx.position_to_offset(Position(0, 2)), 1)  # inside pair -> codepoint start

    def test_clamping_and_ranges(self):
        idx = LineIndex.from_text("a😀\nb")
        self.assertEqual(idx.position_to_offset(Position(0, 99)), 2)
        self.assertEqual(idx.position_to_offset(Position(99, 0)), 5)
        self.assertEqual(idx.position_to_offset(Position(-1, -1)), 0)
        self.assertEqual(idx.offsets_to_range(0, 2), Range(Position(0, 0), Position(0, 3)))
        self.assertEqual(idx.range_offsets(Range(Position(0, 0), Position(0, 3))), (0, 2))
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_text -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `LineIndex`**

Precompute line start offsets (split on `\n`), content end offsets (trim `\r`), and per-line UTF-16 lengths (sum `len(ch.encode("utf-16-le")) // 2` over the line content). `offset_to_position` finds the line with `bisect_right(line_starts, offset) - 1` and computes the UTF-16 length of `text[line_start:offset]`. `position_to_offset` clamps line/character, walks characters accumulating UTF-16 units, and returns the offset of the code point containing the requested unit (not splitting a surrogate pair); character past the line content clamps to the line content end. Helper `split_lines_content(text) -> list[str]` may live here for renderer use.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_text -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/text.py tests/test_text.py
git commit -m "feat: add UTF-16 line index for LSP positions"
```

---

### Task 3: Atom scan (`tokens.py`)

**Files:**
- Create: `lsp_workbench/tokens.py`, `tests/test_tokens.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Atom`: `index: int`, `text: str`, `start: int`, `end: int` (Python offsets), `kind: str` (`"word"` | `"number"`), `line: int`, `character: int`, `end_line: int`, `end_character: int` (UTF-16).
  - `def scan_atoms(text: str, index: LineIndex | None = None) -> list[Atom]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_tokens.py
import unittest
from lsp_workbench.tokens import scan_atoms

class TokensTest(unittest.TestCase):
    def test_skips_punctuation_and_includes_comment_words(self):
        atoms = scan_atoms("class Demo { /*@ requires x > 0; @*/ }")
        self.assertEqual([a.text for a in atoms], ["class", "Demo", "requires", "x", "0"])
        self.assertEqual([a.kind for a in atoms], ["word", "word", "word", "word", "number"])
        self.assertEqual([a.index for a in atoms], [0, 1, 2, 3, 4])
        req = atoms[2]
        self.assertEqual((req.start, req.end), (17, 25))
        self.assertEqual((req.line, req.character), (0, 17))
        self.assertEqual((req.end_line, req.end_character), (0, 25))

    def test_unicode_words(self):
        atoms = scan_atoms("café = naïve_1")
        self.assertEqual([a.text for a in atoms], ["café", "naïve_1"])

    def test_utf16_positions(self):
        atoms = scan_atoms("a = 😀foo")
        foo = atoms[-1]
        self.assertEqual(foo.text, "foo")
        self.assertEqual((foo.line, foo.character), (0, 6))
        self.assertEqual((foo.end_line, foo.end_character), (0, 9))

    def test_empty_and_crlf(self):
        self.assertEqual(scan_atoms(""), [])
        self.assertEqual(scan_atoms("{}();"), [])
        atoms = scan_atoms("a\r\nb c")
        self.assertEqual([(a.text, a.line, a.character) for a in atoms],
                         [("a", 0, 0), ("b", 1, 0), ("c", 1, 2)])
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_tokens -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `scan_atoms`**

Scan with `re.compile(r"\w+", re.UNICODE)`; `kind = "number" if token.isdigit() else "word"`; convert offsets to positions through `index or LineIndex.from_text(text)`. Punctuation, whitespace and symbols are skipped.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_tokens -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/tokens.py tests/test_tokens.py
git commit -m "feat: scan word and number atoms as probe positions"
```

---

### Task 4: Workspace path scrubber (`scrub.py`)

**Files:**
- Create: `lsp_workbench/scrub.py`, `tests/test_scrub.py`

**Interfaces:**
- Produces:
  - `class WorkspaceScrubber(root: Path)`; `scrub_text(text: str) -> str`; `scrub(value: Any) -> Any` (recurses dicts, lists, tuples; applies to both keys and values; other types unchanged).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_scrub.py
import unittest
from pathlib import Path
from lsp_workbench.scrub import WorkspaceScrubber

class ScrubTest(unittest.TestCase):
    def setUp(self):
        self.root = Path("/tmp/ws")
        self.scrub = WorkspaceScrubber(self.root)

    def test_paths_and_root(self):
        self.assertEqual(self.scrub.scrub_text("see /tmp/ws/src/A.java:3"), "see src/A.java:3")
        self.assertEqual(self.scrub.scrub_text("root /tmp/ws"), "root .")
        self.assertEqual(self.scrub.scrub_text("root /tmp/ws/"), "root .")

    def test_file_uris(self):
        self.assertEqual(self.scrub.scrub_text("file:///tmp/ws/src/A.java"), "src/A.java")
        self.assertEqual(self.scrub.scrub_text("file:///tmp/ws"), ".")

    def test_outside_and_lookalike_unchanged(self):
        self.assertEqual(self.scrub.scrub_text("/tmp/ws-other/A.java"), "/tmp/ws-other/A.java")
        self.assertEqual(self.scrub.scrub_text("/tmp/other/A.java"), "/tmp/other/A.java")

    def test_recursive_scrub(self):
        value = {"uri": "file:///tmp/ws/a", "/tmp/ws/key": ["/tmp/ws/b", 7, ("/tmp/ws/c",)]}
        self.assertEqual(self.scrub.scrub(value),
                         {"uri": "a", "key": ["b", 7, ("c",)]})

    def test_filesystem_root_is_not_scrubbed(self):
        self.assertEqual(WorkspaceScrubber(Path("/")).scrub_text("/a/b"), "/a/b")
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_scrub -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `WorkspaceScrubber`**

Build replacement pairs, longest first: `(str(root) + os.sep, "")`, `(root.as_uri() + "/", "")`, `(str(root), ".")`, `(root.as_uri(), ".")` (also `root.as_posix()` if different); skip scrubbing when `root.resolve() == Path(root.anchor)` (filesystem root) or root is relative. For path boundaries, only replace `str(root)` when followed by separator or end (the listed pairs with separator handle the nested case; the bare root replacement must check the following character is not an identifier/path character to keep `/tmp/ws-other` unchanged). Recursively transform mappings (keys and values), lists, tuples; strings via `scrub_text`; everything else unchanged.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_scrub -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/scrub.py tests/test_scrub.py
git commit -m "feat: scrub workspace-root paths from server strings"
```

---

### Task 5: Method registry, capability snapshot, probe plan (`plan.py`)

**Files:**
- Create: `lsp_workbench/plan.py`, `tests/test_plan.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class MethodSpec`: `method: str`, `probe_kind: str` (`"position" | "range" | "document" | "selection" | "resolve" | "workspace"`), `capability: str`, `label: str`.
  - `METHODS: tuple[MethodSpec, ...]` — exactly these 29 entries (order as listed):
    position: `textDocument/hover` (`hoverProvider`), `textDocument/definition` (`definitionProvider`), `textDocument/declaration` (`declarationProvider`), `textDocument/typeDefinition` (`typeDefinitionProvider`), `textDocument/implementation` (`implementationProvider`), `textDocument/references` (`referencesProvider`), `textDocument/documentHighlight` (`documentHighlightProvider`), `textDocument/completion` (`completionProvider`), `textDocument/signatureHelp` (`signatureHelpProvider`), `textDocument/prepareRename` (`renameProvider.prepareProvider`), `textDocument/rename` (`renameProvider`), `textDocument/linkedEditingRange` (`linkedEditingRangeProvider`);
    range: `textDocument/codeAction` (`codeActionProvider`), `textDocument/rangeFormatting` (`documentRangeFormattingProvider`);
    document: `textDocument/documentSymbol` (`documentSymbolProvider`), `textDocument/diagnostic` (`diagnosticProvider`), `textDocument/semanticTokens/full` (`semanticTokensProvider`), `textDocument/foldingRange` (`foldingRangeProvider`), `textDocument/codeLens` (`codeLensProvider`), `textDocument/documentLink` (`documentLinkProvider`), `textDocument/inlayHint` (`inlayHintProvider`), `textDocument/formatting` (`documentFormattingProvider`), `textDocument/documentColor` (`documentColorProvider`);
    selection: `textDocument/selectionRange` (`selectionRangeProvider`);
    resolve: `codeLens/resolve` (`codeLensProvider.resolveProvider`), `inlayHint/resolve` (`inlayHintProvider.resolveProvider`), `documentLink/resolve` (`documentLinkProvider.resolveProvider`);
    workspace: `workspace/symbol` (`workspaceSymbolProvider`).
  - `@dataclass(frozen=True) class CapabilitySnapshot`: `base: dict[str, Any]`, `registered: dict[str, Any] = field(default_factory=dict)`; `supports_spec(spec: MethodSpec) -> bool`; `supports_method(method: str) -> bool`; `unprobed_capabilities() -> list[str]`.
  - `@dataclass(frozen=True) class Probe`: `probe_id: str` (`p:000000` for positions, `r:000000` for ranges), `kind: str` (`"position" | "range"`), `atom: Atom | None`, `position: tuple[int, int] | None`, `range: tuple[int, int, int, int] | None`.
  - `@dataclass(frozen=True) class ProbePlan`: `atoms`, `positions`, `ranges`, `document_methods`, `position_methods`, `range_methods`, `resolve_methods`, `selection_method: MethodSpec | None`, `workspace_query_method: MethodSpec | None`, `workspace_queries: tuple[str, ...]`, `total_atoms: int`, `truncated: bool`.
  - `def build_plan(text: str, snapshot: CapabilitySnapshot, *, max_probes: int = 2000, diagnostic_ranges: Sequence[tuple[int, int, int, int]] = (), semantic_token_starts: Sequence[tuple[int, int]] = ()) -> ProbePlan`.
  - `def position_params(spec, uri, position, *, atom_text=None)`, `def range_params(spec, uri, range_, diagnostics)`, `def document_params(spec, uri, *, whole_range, selection_positions=(), query=None)`, `def resolve_params(spec, item)` — returning `lsprotocol.types` params objects; `diagnostics` are plain normalized diagnostic dicts.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_plan.py
import unittest
from lsprotocol import types
from lsp_workbench.plan import (METHODS, CapabilitySnapshot, build_plan,
    document_params, position_params, range_params, resolve_params)
from lsp_workbench.text import LineIndex

def spec(method):
    return next(m for m in METHODS if m.method == method)

class PlanTest(unittest.TestCase):
    def test_registry_has_29_methods(self):
        self.assertEqual(len(METHODS), 29)
        self.assertEqual(len({m.method for m in METHODS}), 29)
        self.assertEqual(spec("textDocument/hover").capability, "hoverProvider")
        self.assertEqual(spec("codeLens/resolve").capability, "codeLensProvider.resolveProvider")

    def test_capability_gating_with_resolve_and_dynamic_overlay(self):
        snap = CapabilitySnapshot(
            base={"hoverProvider": True, "referencesProvider": False,
                  "renameProvider": {"prepareProvider": True},
                  "codeLensProvider": {"resolveProvider": True},
                  "experimentalThing": {}},
            registered={"textDocument/completion": True})
        self.assertTrue(snap.supports_spec(spec("textDocument/hover")))
        self.assertFalse(snap.supports_spec(spec("textDocument/references")))
        self.assertTrue(snap.supports_spec(spec("textDocument/prepareRename")))
        self.assertTrue(snap.supports_spec(spec("textDocument/rename")))
        self.assertTrue(snap.supports_spec(spec("codeLens/resolve")))
        self.assertTrue(snap.supports_spec(spec("textDocument/completion")))
        self.assertEqual(snap.unprobed_capabilities(), ["experimentalThing"])
        self.assertFalse(CapabilitySnapshot(base={"renameProvider": True}).supports_spec(
            spec("textDocument/prepareRename")))

    def test_probe_plan_cap_and_order(self):
        snap = CapabilitySnapshot(base={"hoverProvider": True, "definitionProvider": True,
                                        "documentSymbolProvider": True})
        text = "class A { void m() { int size = 0; } }"
        plan = build_plan(text, snap)
        self.assertEqual([a.text for a in plan.atoms],
                         ["class", "A", "void", "m", "int", "size", "0"])
        self.assertFalse(plan.truncated)
        self.assertEqual(plan.total_atoms, 7)
        self.assertEqual(len(plan.positions), 7)
        self.assertEqual([m.method for m in plan.position_methods],
                         ["textDocument/hover", "textDocument/definition"])
        self.assertEqual([m.method for m in plan.document_methods], ["textDocument/documentSymbol"])
        self.assertEqual(plan.positions[0].probe_id, "p:000000")
        self.assertEqual(plan.positions[-1].probe_id, "p:000006")

    def test_max_probes_bounds_all_atom_probes(self):
        snap = CapabilitySnapshot(base={"hoverProvider": True, "documentSymbolProvider": True})
        text = "alpha beta gamma delta"
        plan = build_plan(text, snap, max_probes=2)
        self.assertTrue(plan.truncated)
        self.assertEqual(plan.total_atoms, 4)
        self.assertEqual([a.text for a in plan.atoms], ["alpha", "beta"])
        self.assertEqual(len(plan.positions), 2)
        self.assertEqual(len(plan.ranges), 2)
        self.assertEqual(plan.workspace_queries, ())

    def test_zero_max_probes_is_unlimited(self):
        snap = CapabilitySnapshot(base={"hoverProvider": True})
        plan = build_plan("a b c", snap, max_probes=0)
        self.assertEqual(len(plan.atoms), 3)
        self.assertFalse(plan.truncated)

    def test_semantic_starts_diagnostics_and_workspace_queries(self):
        snap = CapabilitySnapshot(base={"hoverProvider": True, "codeActionProvider": True,
                                        "workspaceSymbolProvider": True})
        idx = LineIndex.from_text("x x\n")
        plan = build_plan("x x\n", snap, semantic_token_starts=[(0, 2)],
                          diagnostic_ranges=[(0, 0, 0, 1)])
        self.assertEqual([(p.position, p.probe_id) for p in plan.positions],
                         [((0, 0), "p:000000"), ((0, 2), "p:000001")])
        self.assertEqual([p.range for p in plan.ranges], [(0, 0, 0, 1)])  # atom + diagnostic deduped
        self.assertEqual(plan.workspace_queries, ("x",))
        self.assertIsNotNone(plan.workspace_query_method)

    def test_params_builders(self):
        p = position_params(spec("textDocument/references"), "file:///a", (1, 2))
        self.assertIsInstance(p, types.ReferenceParams)
        self.assertTrue(p.context.include_declaration)
        self.assertEqual(position_params(spec("textDocument/rename"), "file:///a", (1, 2), atom_text="x").new_name, "x")
        self.assertEqual(position_params(spec("textDocument/completion"), "file:///a", (1, 2)).context.trigger_kind,
                         types.CompletionTriggerKind.Invoked)
        p = position_params(spec("textDocument/signatureHelp"), "file:///a", (1, 2))
        self.assertEqual(p.context.trigger_kind, types.SignatureHelpTriggerKind.Invoked)
        diags = [{"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}},
                  "message": "m", "severity": 1},
                 {"range": {"start": {"line": 5, "character": 0}, "end": {"line": 5, "character": 1}},
                  "message": "far", "severity": 1}]
        p = range_params(spec("textDocument/codeAction"), "file:///a", (0, 0, 0, 1), diags)
        self.assertIsInstance(p, types.CodeActionParams)
        self.assertEqual(len(p.context.diagnostics), 1)
        self.assertEqual(p.context.diagnostics[0].message, "m")
        p = range_params(spec("textDocument/rangeFormatting"), "file:///a", (0, 0, 0, 1), diags)
        self.assertEqual((p.options.tab_size, p.options.insert_spaces), (4, True))
        sel = document_params(spec("textDocument/selectionRange"), "file:///a",
                              whole_range=(0, 0, 0, 1), selection_positions=[(0, 0), (0, 1)])
        self.assertEqual([(x.line, x.character) for x in sel.positions], [(0, 0), (0, 1)])
        self.assertIsInstance(document_params(spec("textDocument/inlayHint"), "file:///a",
                              whole_range=(0, 0, 2, 0)), types.InlayHintParams)
        self.assertEqual(document_params(spec("workspace/symbol"), "file:///a", whole_range=(0, 0, 0, 0),
                                         query="foo").query, "foo")
        lens = resolve_params(spec("codeLens/resolve"), {"range": {"start": {"line": 0, "character": 0},
                              "end": {"line": 0, "character": 0}}, "command": {"title": "t", "command": "c"}})
        self.assertIsInstance(lens, types.CodeLens)
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_plan -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `plan.py`**

Registry table as listed. Capability walk: dynamic `registered[method]` wins; otherwise split capability on `.`, walk `base`; a boolean final `True` or a dict final value is truthy support; a missing intermediate or a non-dict intermediate for a deeper path is unsupported; final value `False`/`None`/missing is unsupported. `unprobed_capabilities`: base keys not matching the root segment of any registry capability, sorted. `build_plan`: scan atoms; retain first N when `max_probes > 0`; positions = retained atom starts unioned with `semantic_token_starts`, deduplicated, sorted by (line, character); `probe_id` sequential `p:%06d`; ranges = retained atom ranges + diagnostic ranges, deduped, sorted by (start_line, start_char, end_line, end_char); `r:%06d`; filter `METHODS` by `probe_kind` and `snapshot.supports_spec`; workspace queries = distinct atom texts of retained atoms sorted; selection method included if supported. Params builders construct `lsprotocol.types` objects: map method names to param classes; `references` uses `ReferenceContext(include_declaration=True)`; `completion` uses `CompletionContext(trigger_kind=CompletionTriggerKind.Invoked)`; `signatureHelp` uses `SignatureHelpContext(trigger_kind=SignatureHelpTriggerKind.Invoked, is_retrigger=False)`; `rename` sets `new_name=atom_text or ""`; `codeAction` includes structured `types.Diagnostic` for diagnostics overlapping the range (closed-interval overlap); `inlayHint` range = whole range; `selectionRange` positions; `workspace/symbol` query; `formatting`/`rangeFormatting` `FormattingOptions(tab_size=4, insert_spaces=True)`; resolve methods structure the plain item back via `lsprotocol.converters.get_converter().structure(item, types.CodeLens | types.InlayHint | types.DocumentLink)`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_plan -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/plan.py tests/test_plan.py
git commit -m "feat: add LSP method registry, capability gating, and probe plan"
```

---

### Task 6: Server presets and configuration (`config.py`)

**Files:**
- Create: `lsp_workbench/config.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `class ConfigError(Exception)`.
  - `@dataclass(frozen=True) class ServerPreset`: `name: str`, `command: tuple[str, ...]`, `language_id: str`, `extensions: tuple[str, ...] = ()`, `root_markers: tuple[str, ...] = ()`, `initialization_options: dict[str, Any] = field(default_factory=dict)`, `settings: dict[str, Any] = field(default_factory=dict)`.
  - `BUILTIN_SERVERS: dict[str, ServerPreset]` with `"jmltk"`.
  - `def load_presets(config_path: Path | None) -> dict[str, ServerPreset]`.
  - `def resolve_server(name: str | None, server_cmd: str | None, language_id: str | None, presets: Mapping[str, ServerPreset], env: Mapping[str, str] | None = None) -> ServerPreset`.
  - `def detect_root(file: Path, preset: ServerPreset) -> Path`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py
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
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_config -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `config.py`**

Read TOML with `tomllib`; validate each server has a non-empty command list and language_id (str fields; lists normalized to tuples; dicts copied). Built-in `jmltk`: command `(os.environ.get("JMLTK_LSP", "jmltk-lsp"), "--stdio")` resolved at `resolve_server` time with the passed env (or `os.environ`), language_id `"java"`, extensions `(".java", ".jml")`, root_markers `("jmlproject.json", ".git")`. `resolve_server`: error if both `name` and `server_cmd` given or neither; ad-hoc splits with `shlex.split`; overrides `language_id` when given. `detect_root`: walk from `file.parent` up to filesystem root, return first directory containing any root marker; else `file.parent.resolve()`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_config -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/config.py tests/test_config.py
git commit -m "feat: add server presets and TOML configuration"
```

---

### Task 7: Deterministic fake LSP server and raw test harness

**Files:**
- Create: `tests/fake_lsp.py`, `tests/raw_lsp.py`, `tests/test_fake_lsp.py`

**Interfaces:**
- Produces:
  - `tests/fake_lsp.py`: runnable script `python3 tests/fake_lsp.py` reading JSON config path from env `FAKE_LSP_CONFIG`. Config keys (all optional): `capabilities` (dict), `responses` (method -> result), `errors` (method -> `{code, message}`), `delays` (method -> seconds), `crash_on` (method name), `push_diagnostics` (`{filename: [diagnostic, ...], "delay_ms": int?}`), `pull_diagnostics` (`{filename: [diagnostic, ...]}`), `late_push` (`{filename, delay_ms, diagnostics}`), `dynamic_registrations` (list of `{delay_ms, registrations: [...]}`), `dynamic_unregistrations` (list of `{delay_ms, unregisterations: [...]}`), `server_requests` (list of `{delay_ms, id, method, params, expect}` to send to the client), `server_logs` (list of `{type: "log"|"show", level, message}`), `request_log` (path; append each received method name and params as JSON lines), `client_response_log` (path; append client responses to server requests).
  - Default responses for every method in `lsp_workbench.plan.METHODS` exist when `"defaults": true` (canonical small value per method; e.g. hover `{"contents": {"kind": "markdown", "value": "hover"}}`, locations `[{"uri": "file://<root>/Demo.java", "range": ...}]` using `root` config key, lists otherwise).
  - Concurrency: requests are handled in tasks so a delayed method does not block others; `initialized` triggers configured dynamic registrations, server requests, logs, and push diagnostics after `didOpen`.
  - `tests/raw_lsp.py`: `class RawLsp` sync helper: `__init__(command: list[str], cwd: Path, env: dict)`, `request(method, params=None, timeout=10.0) -> dict` (returns full JSON-RPC message and collects interleaved notifications in `self.notifications`), `send_request_raw(method, params=None) -> str` (returns the request id without waiting), `notify(method, params=None)`, `recv(timeout=5.0) -> dict | None`, `respond(msg_id, result)`, `wait(timeout=5.0) -> int | None` (waits for process exit, returns return code), `close()`; helpers `FULL_CAPABILITIES` (all registry capability keys; resolve providers as dicts `{"resolveProvider": True}`; `renameProvider` as `{"prepareProvider": True}`) and `write_config(dir, root, **overrides) -> Path` (writes JSON with `root`, `defaults: true` and overrides).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_fake_lsp.py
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
```

(Implement `send_request_raw` / `wait` in `RawLsp` as part of this task: send without waiting for the response, and wait for process exit returning the return code.)

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_fake_lsp -v`
Expected: FAIL — modules missing.

- [ ] **Step 3: Implement `tests/raw_lsp.py` and `tests/fake_lsp.py`**

- `raw_lsp.py`: framing read/write on `subprocess.Popen` pipes (`Content-Length` bytes), pending map, `recv` with timeout via `selectors` on the pipe, responses matched to requests; `request()` skips interleaved notifications (collects them in `self.notifications`), `respond()` writes a response; helpers `FULL_CAPABILITIES` (all registry capability keys set true; resolve providers as dicts `{"resolveProvider": True}`, `renameProvider` as `{"prepareProvider": True}`), `write_config(dir, root, **overrides) -> Path` writes JSON (adds `"root": str(root)`, `"defaults": True`).
- `fake_lsp.py`: async read loop (summary: read `sys.stdin.buffer` frames, dispatch each request to an `asyncio.create_task` so delays don't block; handle `$/cancelRequest` by ignoring/cancelling by id; handle `initialize`/`initialized`/`shutdown`/`exit`/`textDocument/didOpen`/`didClose`; on `didOpen` schedule push diagnostics after configured delay; on `initialized` schedule dynamic registrations/unregistrations, server requests, logs; on request: log method/params to `request_log`; if `crash_on` matches → `os._exit(1)`; if `delays[method]` → `await asyncio.sleep(delay)` then continue; if `errors[method]` → error response; `textDocument/diagnostic` → configured pull result or empty `{"kind": "full", "items": []}`; `defaults` true → fallback response per method from a `DEFAULT_RESPONSES` table; unknown method → error -32601; write response `{"jsonrpc": "2.0", "id": id, "result": result}`). Server→client requests use fresh ids `s1, s2, …`, log client responses to `client_response_log`.
- Commit.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_fake_lsp -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/fake_lsp.py tests/raw_lsp.py tests/test_fake_lsp.py
git commit -m "test: add deterministic fake LSP server and raw test client"
```

---

### Task 8: LSP session over pygls (`client.py`)

**Files:**
- Create: `lsp_workbench/client.py`, `tests/session_util.py`, `tests/test_client.py`

**Interfaces:**
- Produces:
  - `class LspStartError(Exception)`.
  - `class OutcomeStatus(str, Enum)`: `OK="ok"`, `ERROR="error"`, `TIMEOUT="timeout"`, `NOT_ADVERTISED="not_advertised"`.
  - `@dataclass(frozen=True) class Outcome`: `status: OutcomeStatus`, `result: Any = None`, `error: dict[str, Any] | None = None`; `to_json() -> dict`.
  - `@dataclass(frozen=True) class ServerLogEntry`: `level: str`, `message: str`.
  - `class LspSession`: `__init__(self, preset: ServerPreset, root: Path, *, timeout: float = 10.0, diagnostics_wait: float = 1.5, registration_wait: float = 0.5, initialization_options: dict | None = None, settings: dict | None = None)`; `async start() -> None`; `async stop() -> None`; `capabilities: CapabilitySnapshot` property; `initialize_result: dict[str, Any]` property; `server_info: dict[str, Any] | None` property; `server_log: list[ServerLogEntry]` property; `alive: bool` property; `async request(method: str, params: Any | None = None, *, timeout: float | None = None) -> Outcome`; `async notify(method: str, params: Any | None = None) -> None`; `async open_file(path: Path, language_id: str, text: str | None = None) -> None`; `async close_file(path: Path) -> None`; `async wait_diagnostics(path: Path) -> list[dict[str, Any]]`; `diagnostics_snapshot(path: Path) -> list[dict[str, Any]]` (frozen); `registrations_log: list[dict[str, Any]]` property.
  - Module-level `CONVERTER = get_converter()` and `to_plain(value)` helper.
  - `supports(method: str) -> bool` convenience on session (delegates to frozen snapshot).
  - Test helper in `tests/session_util.py`: `def make_fake(tmpdir: Path, root: Path, *, request_log: Path | None = None, **fake_overrides) -> Path` (writes config via `raw_lsp.write_config` and returns the config path); `async def start_session(command: Sequence[str], root: Path, config: Path, **session_kwargs) -> LspSession` (sets `FAKE_LSP_CONFIG` in `os.environ` for the duration of `start()` and returns the started session); `def read_request_methods(log: Path) -> list[str]` (method names from JSON-lines request log); `def make_ws(case: unittest.TestCase, **fake_overrides) -> tuple[Path, Path]` (creates temp dir/workspace with `Demo.java` containing `"class Demo {}", registers cleanup on `case`, writes the fake config via `make_fake`, returns `(root, config)`).
- pygls usage: `pygls.lsp.client.BaseLanguageClient` (or `LanguageClient`) started with `await client.start_io(*preset.command, cwd=root)`; handlers registered with `@client.feature("workspace/configuration")` etc.; outbound typed params unstructured through `CONVERTER` before `client.protocol.send_request(method, params, msg_id=req_id)`; await via `asyncio.wrap_future`; responses unstructured through `CONVERTER`; notifications via `client.protocol.notify(method, params)`.

- [ ] **Step 1: Write the failing tests** (`unittest.IsolatedAsyncioTestCase`)

Create `tests/session_util.py` with `make_fake`, `start_session`, `read_request_methods` as defined above (use `unittest.mock.patch.dict(os.environ, {"FAKE_LSP_CONFIG": str(config)})` around `await session.start()`; command is `[sys.executable, str(fake_lsp.__file__)]`, preset name `"fake"`, language id `"java"`).

```python
class ClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_initialize_capabilities_and_stop(self):
        # fake caps {"hoverProvider": True}
        root, cfg = make_ws(self, capabilities={"hoverProvider": True})
        sess = await start_session([sys.executable, str(fake_lsp.__file__)], root, cfg)
        self.assertTrue(sess.supports("textDocument/hover"))
        self.assertFalse(sess.supports("textDocument/definition"))
        self.assertTrue(sess.initialize_result["capabilities"]["hoverProvider"])
        await sess.stop()

    async def test_request_outcomes(self):
        # fake caps: hoverProvider, definitionProvider, completionProvider; errors definition; delays completion
        root = ...
        root, cfg = make_ws(self, capabilities={"hoverProvider": True, "definitionProvider": True,
            "completionProvider": True}, errors={"textDocument/definition": {"code": -32603, "message": "boom"}},
            delays={"textDocument/completion": 5.0},
            responses={"textDocument/hover": {"contents": {"kind": "markdown", "value": "hover"}}})
        sess = await start_session([sys.executable, str(fake_lsp.__file__)], root, cfg)
        ok = await sess.request("textDocument/hover", types.HoverParams(...))
        self.assertEqual(ok.status, OutcomeStatus.OK)
        self.assertEqual(ok.result["contents"]["value"], "hover")
        na = await sess.request("textDocument/references", types.ReferenceParams(...))
        self.assertEqual(na.status, OutcomeStatus.NOT_ADVERTISED)
        err = await sess.request("textDocument/definition", types.DefinitionParams(...))
        self.assertEqual(err.status, OutcomeStatus.ERROR)
        self.assertEqual(err.error["code"], -32603)
        slow = await sess.request("textDocument/completion", types.CompletionParams(...), timeout=0.2)
        self.assertEqual(slow.status, OutcomeStatus.TIMEOUT)
        # later request still succeeds (fake handles concurrently)
        again = await sess.request("textDocument/hover", types.HoverParams(...))
        self.assertEqual(again.status, OutcomeStatus.OK)

    async def test_dynamic_registration_and_unregistration(self):
        # caps hover; registration for references after 50ms; registration_wait=0.5
        self.assertTrue(sess.supports("textDocument/references"))
        # second case: late registration at 800ms with registration_wait=0.3 -> not in snapshot, logged
        self.assertFalse(sess.supports("textDocument/completion"))
        self.assertTrue(any(e.get("method") == "textDocument/completion" for e in sess.registrations_log))

    async def test_diagnostics_barrier_merges_push_and_pull_and_freezes(self):
        # pull diagnostics = [item B]; push = [item A, item B]; late_push = [item C] at 400ms
        await sess.open_file(path, "java", "class Demo {}")
        snap = await sess.wait_diagnostics(path)
        self.assertEqual([d["message"] for d in snap], ["A", "B"])  # deduped, sorted
        await asyncio.sleep(0.7)
        self.assertEqual([d["message"] for d in sess.diagnostics_snapshot(path)], ["A", "B"])

    async def test_server_requests_and_logs(self):
        # fake config: server_requests = [configuration, workspace/workspaceFolders, workspace/applyEdit,
        #   an unknown method "workspace/unknown", window/logMessage "hello"]
        root, cfg = make_ws(self, **server_requests_fixture("client_responses.jsonl"))
        log = root.parent / "client_responses.jsonl"
        sess = await start_session([sys.executable, str(fake_lsp.__file__)], root, cfg,
                                   settings={"lint": True})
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

# `server_requests_fixture(name)` returns fake overrides with ``client_response_log`` set to
# ``name`` relative to the workspace root, and ``server_requests``:
#   [ {"id": "s1", "method": "workspace/configuration", "params": {"items": [{"section": "x"}]}},
#     {"id": "s2", "method": "workspace/workspaceFolders", "params": None},
#     {"id": "s3", "method": "workspace/applyEdit", "params": {"edit": {"changes": {}}}},
#     {"id": "s4", "method": "workspace/unknown", "params": {}},
#     {"id": "s5", "method": "window/logMessage", "params": {"type": 3, "message": "hello"}} ]
# (window/logMessage is a notification with no id; the fake logs the four responses in order).
# Define it in tests/session_util.py.

    async def test_start_failure(self):
        with self.assertRaises(LspStartError):
            await LspSession(ServerPreset("bad", (sys.executable, "-c", "import sys; sys.exit(1)"), "java"), root).start()
```

Also `test_open_close_notifications_logged`: `open_file` then `close_file`; fake `request_log` has `textDocument/didOpen` (with text/languageId/version 1) and `textDocument/didClose`.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_client -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `client.py`**

- Use pygls `BaseLanguageClient`; register feature handlers before `start_io`: `workspace/configuration` (return `[self._settings]`), `workspace/workspaceFolders` (return `[{"uri": root.as_uri(), "name": root.name}]`), `window/workDoneProgress/create` (None), `window/showMessageRequest` (None), `workspace/applyEdit` (return `types.ApplyWorkspaceEditResult(applied=False)` or plain dict), `client/registerCapability` (record registrations by method/id; return None), `client/unregisterCapability` (remove ids; return None), `textDocument/publishDiagnostics` (record push diagnostics by URI unless frozen; record late pushes after freeze in a separate ignored list), `window/logMessage`/`window/showMessage` (append `ServerLogEntry`), `$/progress`/`telemetry/event` (ignore), plus generic fallback for unknown server requests returning JSON-RPC method-not-found (register via protocol feature manager or let pygls default error; verify with test).
- `start()`: spawn with `start_io(*preset.command, cwd=str(root))`; call `initialize_async(types.InitializeParams(process_id=None, root_uri=root.as_uri(), capabilities=CLIENT_CAPABILITIES, workspace_folders=[...], initialization_options=...))` with timeout; store result; send `initialized(types.InitializedParams())`; wait registration quiescence (track last-received server message timestamps + wait until 250 ms quiet, bounded by `registration_wait`, minimum one loop turn); freeze `CapabilitySnapshot(base=CONVERTER.unstructure(init.capabilities), registered=...)`; snapshot initialize result/server info plain (and scrub later in sweep); any spawn/initialize error/timeout → `LspStartError`.
- `request()`: if not supported in frozen snapshot → `Outcome(NOT_ADVERTISED)`; if not alive → `Outcome(ERROR, error={"code": None, "message": "server exited unexpectedly"})`; allocate id `lspwb-{n}`; `params_plain = CONVERTER.unstructure(params) if params is not None else None`; `future = client.protocol.send_request(method, params_plain, msg_id=req_id)`; `await asyncio.wait_for(asyncio.wrap_future(future), timeout or default)`; on TimeoutError: `client.protocol.notify("$/cancelRequest", {"id": req_id})` and return TIMEOUT; on JSON-RPC error exception (pygls `JsonRpcException`/`ResponseError` or similar; inspect at implementation) → ERROR with code/message/data; on success `Outcome(OK, to_plain(result))`. Never raise.
- `open_file`: read text if None (UTF-8), `didOpen` notification with `TextDocumentItem(uri, language_id, version=1, text)`; record opened path/uri. `close_file`: `didClose`.
- `wait_diagnostics(path)`: wait push quiescence: loop until no push notification for this URI for 250 ms or `diagnostics_wait` elapsed (use an asyncio event updated on notifications); if `textDocument/diagnostic` supported, call `request(...)` with `DiagnosticParams(text_document=...)` (use timeout >= diagnostics_wait? use default request timeout) and take `result.get("items", [])`; merge push (plain dict items) + pull (plain), dedupe by key `(range.start.line, range.start.character, range.end.line, range.end.character, severity, code, source, message)` keeping first after sorting? Exact rule: combine pull items then push items, skip duplicates by key, then sort by (start line, start char, end line, end char, severity or 0, source or "", message); freeze snapshot in `self._frozen_diagnostics[path] = snapshot`. Late push after freeze ignored for snapshot.
- `stop()`: `shutdown` request with timeout, `exit` notification, wait briefly for process exit, terminate/kill fallback.
- Logging/timing not stored in outcomes.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_client -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/client.py tests/test_client.py
git commit -m "feat: add pygls-based LSP session with diagnostics barrier"
```

---

### Task 9: Result normalization, semantic tokens, location resolution (`model.py`)

**Files:**
- Create: `lsp_workbench/model.py`, `tests/test_model.py`

**Interfaces:**
- Produces:
  - `class NormalizeContext`: `root: Path`, `scrubber: WorkspaceScrubber`, `allow_external_snippets: bool = False`, `index_cache: dict[Path, LineIndex] = field(default_factory=dict)`, `read_text: Callable[[Path], str] | None = None`.
  - `def normalize_result(method: str, result: Any, ctx: NormalizeContext, legend: dict[str, Any] | None = None) -> Any` — returns JSON-like normalized value (method-specific functions below); `result` is a plain dict/list/None.
  - `def decode_semantic_tokens(data: list[int], legend: dict[str, Any] | None) -> list[dict[str, Any]]` — each token `{"line", "character", "length", "type", "modifiers", "type_name", "modifier_names"}`.
  - `def resolve_location(uri: str, range_dict: dict[str, Any], ctx: NormalizeContext) -> dict[str, Any]` — `{"uri", "path", "workspace_path", "line", "character", "end_line", "end_character", "snippet", "in_workspace", "readable"}` (path is raw absolute path, scrubbed at dataset storage; workspace_path relative or None; line/character 0-based).
  - `def normalize_edit(edit: dict[str, Any], ctx: NormalizeContext) -> list[dict[str, Any]]` — edit previews `{"uri", "path", "workspace_path", "start_line", "start_character", "end_line", "end_character", "old_text", "new_text", "kind"}` where kind is `"replace" | "insert" | "delete" | "snippet"`.
  - `def normalize_diagnostics(items: list[dict], ctx: NormalizeContext) -> list[dict]`; `def normalize_hover(result, ctx)`; `normalize_locations(method, result, ctx)`; `normalize_document_symbols`; `normalize_completion`; `normalize_signature_help`; `normalize_code_actions`; `normalize_code_lens`; `normalize_inlay_hints`; `normalize_document_links`; `normalize_document_colors`; `normalize_folding_ranges`; `normalize_selection_ranges`; `normalize_workspace_symbols`; `normalize_edits` (formatting/rename): all return JSON-like dicts with `"kind"` tag for the renderer.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_model.py
import tempfile, unittest
from pathlib import Path
from lsp_workbench.model import NormalizeContext, decode_semantic_tokens, normalize_result, normalize_edit
from lsp_workbench.scrub import WorkspaceScrubber

class ModelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "ws"; self.root.mkdir()
        (self.root / "A.java").write_text("line0\nline1\nline2\nline3\n")
        outside = Path(self.tmp.name) / "B.java"; outside.write_text("outside\n")
        self.outside = outside
        self.ctx = NormalizeContext(root=self.root, scrubber=WorkspaceScrubber(self.root))

    def loc(self, line=1):
        return {"uri": (self.root / "A.java").as_uri(),
                "range": {"start": {"line": line, "character": 0}, "end": {"line": line, "character": 5}}}

    def test_hover_markdown(self):
        res = normalize_result("textDocument/hover", {"contents": {"kind": "markdown", "value": "**x**"},
            "range": self.loc(0)["range"]}, self.ctx)
        self.assertEqual(res["kind"], "hover")
        self.assertEqual(res["markdown"], "**x**")

    def test_locations_snippets_and_external_policy(self):
        res = normalize_result("textDocument/definition", self.loc(1), self.ctx)
        loc = res["locations"][0]
        self.assertEqual(loc["workspace_path"], "A.java")
        self.assertEqual((loc["line"], loc["character"]), (1, 0))
        self.assertEqual(loc["snippet"], "line0\nline1\nline2")
        self.assertTrue(loc["in_workspace"])
        out = {"uri": self.outside.as_uri(), "range": self.loc(0)["range"]}
        loc = normalize_result("textDocument/definition", out, self.ctx)["locations"][0]
        self.assertFalse(loc["in_workspace"]); self.assertIsNone(loc["snippet"]); self.assertIsNone(loc["workspace_path"])
        ctx2 = NormalizeContext(root=self.root, scrubber=WorkspaceScrubber(self.root), allow_external_snippets=True)
        loc = normalize_result("textDocument/definition", out, ctx2)["locations"][0]
        self.assertEqual(loc["snippet"], "outside")

    def test_diagnostics_scrub_and_sort(self):
        items = [{"range": {"start": {"line": 2, "character": 0}, "end": {"line": 2, "character": 1}},
                  "message": f"at {self.root}/A.java", "severity": 1, "source": "s"}]
        res = normalize_result("textDocument/diagnostic", {"kind": "full", "items": items}, self.ctx)
        self.assertEqual(res["diagnostics"][0]["message"], "at A.java")

    def test_semantic_tokens_decode(self):
        legend = {"tokenTypes": ["keyword", "variable"], "tokenModifiers": ["declaration"]}
        toks = decode_semantic_tokens([0, 0, 3, 0, 1, 1, 2, 4, 1, 0], legend)
        self.assertEqual([(t["line"], t["character"], t["length"], t["type_name"], t["modifier_names"]) for t in toks],
                         [(0, 0, 3, "keyword", ["declaration"]), (1, 2, 4, "variable", [])])
        self.assertEqual(decode_semantic_tokens([], None), [])

    def test_code_action_edit_preview(self):
        action = {"title": "Add name", "kind": "quickfix", "edit": {"documentChanges": [
            {"textDocument": {"uri": (self.root / "A.java").as_uri(), "version": -1}, "edits": [
                {"range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 5}},
                 "newText": "X"}]}]}}
        res = normalize_result("textDocument/codeAction", [action], self.ctx)
        a = res["actions"][0]
        e = a["edit_preview"][0]
        self.assertEqual((e["old_text"], e["new_text"], e["kind"]), ("line1", "X", "replace"))
        self.assertEqual(e["workspace_path"], "A.java")

    def test_none_and_empty_results_are_safe(self):
        for method in ("textDocument/hover", "textDocument/definition", "textDocument/codeAction",
                       "textDocument/documentSymbol", "textDocument/completion", "textDocument/references"):
            self.assertIsNotNone(normalize_result(method, None, self.ctx))
            self.assertIsNotNone(normalize_result(method, [], self.ctx))

    def test_code_lens_inlay_link_color_folding(self):
        rg = self.loc(0)["range"]
        self.assertEqual(normalize_result("textDocument/codeLens", [{"range": rg, "command": {
            "title": "Verify", "command": "jml.verify.vcg", "arguments": [1]}}], self.ctx)["lenses"][0]["title"], "Verify")
        self.assertEqual(normalize_result("textDocument/inlayHint", [{"position": {"line": 0, "character": 1},
            "label": "int"}], self.ctx)["hints"][0]["label"], "int")
        links = normalize_result("textDocument/documentLink", [{"range": rg, "target": (self.root / "A.java").as_uri()}], self.ctx)
        self.assertEqual(links["links"][0]["workspace_path"], "A.java")
        colors = normalize_result("textDocument/documentColor", [{"range": rg, "color": {
            "red": 4, "green": 5, "blue": 6, "alpha": 1}}], self.ctx)
        self.assertEqual(colors["colors"][0]["red"], 4)
        folds = normalize_result("textDocument/foldingRange", [{"startLine": 0, "endLine": 2, "kind": "region"}], self.ctx)
        self.assertEqual(folds["ranges"][0]["end_line"], 2)

    def test_symbols_completion_signature_selection_workspace(self):
        syms = normalize_result("textDocument/documentSymbol", [{"name": "A", "kind": 5, "range": self.loc(0)["range"],
            "selectionRange": self.loc(0)["range"], "children": []}], self.ctx)
        self.assertEqual(syms["symbols"][0]["name"], "A")
        comp = normalize_result("textDocument/completion", {"isIncomplete": False, "items": [
            {"label": "foo", "kind": 3, "detail": "int", "documentation": "doc"}]}, self.ctx)
        self.assertEqual(comp["items"][0]["label"], "foo")
        sig = normalize_result("textDocument/signatureHelp", {"signatures": [{"label": "f(int)",
            "parameters": [{"label": "x"}]}], "activeSignature": 0, "activeParameter": 0}, self.ctx)
        self.assertEqual(sig["signatures"][0]["label"], "f(int)")
        sel = normalize_result("textDocument/selectionRange", [{"range": self.loc(0)["range"],
            "parent": {"range": self.loc(1)["range"]}}], self.ctx)
        self.assertEqual(sel["ranges"][0]["parent"]["start_line"], 1)
        ws = normalize_result("workspace/symbol", [{"name": "A", "kind": 5,
            "location": {"uri": (self.root / "A.java").as_uri(), "range": self.loc(0)["range"]}}], self.ctx)
        self.assertEqual(ws["symbols"][0]["workspace_path"], "A.java")
        linked = normalize_result("textDocument/linkedEditingRange", {"ranges": [self.loc(0)["range"]]}, self.ctx)
        self.assertEqual(len(linked["ranges"]), 1)
        fmt = normalize_result("textDocument/formatting", [{"range": self.loc(0)["range"], "newText": "x"}], self.ctx)
        self.assertEqual(fmt["edits"][0]["new_text"], "x")
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_model -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `model.py`**

Normalizers take plain LSP dicts (camelCase keys). `resolve_location`: `file:` URIs → path via `Path(unquote(urlparse(uri).path))` (handle Windows drive paths by stripping leading slash before `X:`); workspace path via `Path.is_relative_to(root.resolve())`; snippet only for workspace files or when `allow_external_snippets`; read via `ctx.read_text` or disk; snippet = lines `max(0, start_line-1)..min(last, end_line+1)` joined by `\n` without trailing newline; unreadable → `readable: False`. `normalize_edit`: apply TextEdit/SnippetTextEdit/AnnotatedTextEdit; compute `old_text` by slicing target line text with `LineIndex.range_offsets` relative to target file (workspace files; external edits show `old_text: None`); `new_text` from `newText` or `snippet.value`; kind `"snippet"` when snippet, `"insert"` if start==end and new non-empty, `"delete"` if new empty and old non-empty, else `"replace"`. Scrub server strings (messages, hover markdown, URIs?) through `ctx.scrubber`; do not scrub snippets/source text. All normalizers return JSON-like dicts with deterministic key order and sorted where specified (diagnostics sorted by range/severity/source/message; locations keep server order except lists from references preserved).

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_model -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/model.py tests/test_model.py
git commit -m "feat: normalize LSP results, semantic tokens, and edit previews"
```

---

### Task 10: Sweep orchestration (`sweep.py`)

**Files:**
- Create: `lsp_workbench/sweep.py`, `tests/test_sweep.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class SweepConfig`: `timeout: float = 10.0`, `concurrency: int = 1`, `max_probes: int = 2000`, `diagnostics_wait: float = 1.5`, `registration_wait: float = 0.5`, `allow_external_snippets: bool = False`.
  - `@dataclass(frozen=True) class SweepOutput`: `files: list[dict[str, Any]]`, `server_failed: bool`.
  - `async def run_sweep(session: LspSession, files: Sequence[tuple[Path, str]], root: Path, config: SweepConfig = SweepConfig()) -> SweepOutput`.
  - File report dict schema: `{"path": str (workspace-relative), "uri": str, "language_id": str, "text": str, "atoms": [{"index","text","start","end","kind","line","character","end_line","end_character"}], "capabilities": dict (scrubbed), "initialize_result": dict (scrubbed), "server_info": dict | None (scrubbed), "server_log": [{"level","message"}] (scrubbed), "errors": [str] (scrubbed), "diagnostics": [normalized diagnostic dicts] (scrubbed), "semantic_tokens": [decoded dicts], "document_results": {method: outcome dict}, "resolve_results": [{"method", "index", "outcome"}], "workspace_results": [{"query", "outcome"}], "probes": [{"probe_id", "kind", "atom_index", "position": [line,char] | None, "range": [sl,sc,el,ec] | None, "results": {method: outcome dict}}], "summary": {"ok": int, "error": int, "timeout": int, "not_advertised": int}, "total_atoms": int, "probes_issued": int, "truncated": bool}`. Outcome dict: `{"status": "ok"|"error"|"timeout"|"not_advertised", "result": ..., "error": {...}|None}` (no timing).

- [ ] **Step 1: Write the failing tests**

Use `tests/session_util.py` from Task 8 (`make_fake`, `start_session`, `read_request_methods`); create the workspace files inline and pass `request_log` when asserting the methods the sweep sent.

```python
class SweepTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # temp workspace with Demo.java "class Demo { int x; }" and Diagnostics.java
        ...

    async def test_full_sweep_issues_all_advertised_requests(self):
        out = await run_sweep(sess, [(demo, "java")], root, SweepConfig())
        rep = out.files[0]
        for key in ("path","uri","language_id","text","atoms","probes","document_results",
                    "workspace_results","diagnostics","semantic_tokens","summary","truncated"):
            self.assertIn(key, rep)
        # request log: every document method once, hover at every atom position, codeAction per range,
        # selectionRange once, resolve calls, workspace/symbol per distinct atom text, no executeCommand
        # all outcome statuses are "ok"
        self.assertEqual(rep["summary"]["error"], 0)
        self.assertFalse(out.server_failed)

    async def test_probe_cap_bounds_all_atom_derived_probes(self):
        out = await run_sweep(sess, [(demo, "java")], root, SweepConfig(max_probes=2))
        rep = out.files[0]
        self.assertTrue(rep["truncated"])
        self.assertEqual(rep["probes_issued"], 2)
        self.assertGreater(rep["total_atoms"], 2)

    async def test_errors_timeouts_and_not_advertised_are_recorded(self):
        # fake caps hoverProvider + definitionProvider; hover error; definition delayed 5s; timeout 0.2
        out = await run_sweep(sess, [(demo, "java")], root, SweepConfig(timeout=0.2))
        rep = out.files[0]
        first = rep["probes"][0]["results"]
        self.assertEqual(first["textDocument/hover"]["status"], "error")
        self.assertEqual(first["textDocument/hover"]["error"]["code"], -32603)
        self.assertEqual(first["textDocument/definition"]["status"], "timeout")
        self.assertEqual(first["textDocument/references"]["status"], "not_advertised")
        # request_log path was passed to make_fake:
        self.assertNotIn("textDocument/references", read_request_methods(request_log))
        self.assertGreater(rep["summary"]["timeout"], 0)
        self.assertGreater(rep["summary"]["not_advertised"], 0)

    async def test_server_crash_mid_sweep(self):
        # crash_on textDocument/hover; the fake process exits on the first hover
        out = await run_sweep(sess, [(demo, "java")], root, SweepConfig())
        self.assertTrue(out.server_failed)
        rep = out.files[0]
        statuses = [p["results"].get("textDocument/hover", {}).get("status") for p in rep["probes"]]
        self.assertIn("error", statuses)
        self.assertTrue(any("server exited" in e for e in rep["errors"]))

    async def test_concurrency_output_identical(self):
        a = await run_sweep(sess1, files, root, SweepConfig(concurrency=1))
        b = await run_sweep(sess2, files, root, SweepConfig(concurrency=3))
        self.assertEqual(json.dumps(a.files, sort_keys=True), json.dumps(b.files, sort_keys=True))

    async def test_workspace_path_scrubbed_everywhere(self):
        # fake hover result contains absolute root path; dataset JSON has no str(root)

    async def test_diagnostics_freeze_used_for_code_action_context(self):
        # fake push+pull; fake request_log codeAction params context contains frozen diagnostics only
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_sweep -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `sweep.py`**

Flow per file in input order: read text (UTF-8), index, `open_file`; `diagnostics = await session.wait_diagnostics(path)`; build `NormalizeContext`; run document methods in registry order via `document_params` (formatting/documentColor/documentSymbol/codeLens/documentLink/inlayHint/foldingRange/diagnostic/semanticTokens/full); normalize each outcome result with `normalize_result` (using legend from capabilities); decode semantic tokens to get token starts; build `ProbePlan` with `diagnostic_ranges` from normalized diagnostics and `semantic_token_starts`; run `selectionRange` once if supported with all plan positions; resolve calls for codeLens/inlayHint/documentLink results if resolve supported (structure each item plain→typed via `resolve_params`, request, normalize; store `resolve_results`); workspace/symbol queries via `workspace_query_method` for `plan.workspace_queries`; per-probe requests: for each probe in order, for each method in `position_methods`/`range_methods`, build params (`position_params` with `atom_text` for rename; `range_params` with normalized diagnostics) and call `session.request`; with `concurrency > 1`, use an `asyncio.Semaphore` and `asyncio.gather` over tasks, storing results in a dict keyed by `(probe_id, method)` and assembling in deterministic order; assemble outcomes as dicts (no timings); scrub all server-derived strings/data except `text` and snippets (apply `scrubber.scrub` to initialize_result, capabilities, server_info, server_log, errors, document/resolve/workspace results, probes results, diagnostics); count statuses; `close_file` in `finally`. For every probe, fill in outcomes for registry methods of that probe kind that the snapshot did not advertise with `{"status": "not_advertised", "result": None, "error": None}` (no request sent); count them in `summary.not_advertised`. If `session.alive` is false at any point: mark current and remaining requests as `{"status": "error", "result": None, "error": {"code": None, "message": "server exited unexpectedly"}}` without network calls, set `server_failed=True`, stop processing remaining files but include the current report. `files` passed as `(absolute_path, language_id)`; report path is workspace-relative posix; uri = path.as_uri(). `diagnostics`: from frozen snapshot normalized; `summary` counts outcomes across document/resolve/workspace/probes. Errors list records start failure messages and crash.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_sweep -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/sweep.py tests/test_sweep.py tests/session_util.py
git commit -m "feat: orchestrate exhaustive sweep with deterministic outcomes"
```

---

### Task 11: Safe Markdown renderer (`markdown.py`)

**Files:**
- Create: `lsp_workbench/markdown.py`, `tests/test_markdown.py`

**Interfaces:**
- Produces: `def escape_html(text: str) -> str`; `def render_markdown(text: str | None) -> str` — returns HTML with only whitelisted tags (`p`, `h1`-`h6`, `pre`, `code`, `strong`, `em`, `ul`, `ol`, `li`, `a`, `br`, `blockquote`), all text HTML-escaped, links only `http://`/`https://` (rendered `rel="noopener"`), no raw HTML, no images.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_markdown.py
import unittest
from lsp_workbench.markdown import escape_html, render_markdown

class MarkdownTest(unittest.TestCase):
    def test_blocks_and_inline(self):
        html = render_markdown("# Title\n\nSome **bold** and `code <x>` and *em*.\n\n```java\nint x = 1;\n```")
        self.assertIn("<h1>Title</h1>", html)
        self.assertIn("<strong>bold</strong>", html)
        self.assertIn("<code>code &lt;x&gt;</code>", html)
        self.assertIn("<em>em</em>", html)
        self.assertIn('<pre><code class="language-java">int x = 1;</code></pre>', html)

    def test_raw_html_and_scripts_are_escaped(self):
        html = render_markdown("<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>")
        self.assertNotIn("<script", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<img", html)

    def test_links_only_http_and_https(self):
        html = render_markdown("[ok](https://example.org) [bad](javascript:alert(1)) ![img](x.png)")
        self.assertIn('<a href="https://example.org" rel="noopener">ok</a>', html)
        self.assertNotIn("javascript:", html.replace("javascript:alert(1)", ""))
        self.assertIn("bad", html)
        self.assertNotIn("<img", html)

    def test_lists_and_none(self):
        self.assertEqual(render_markdown(None), "")
        html = render_markdown("- a\n- b")
        self.assertIn("<ul><li>a</li><li>b</li></ul>", html)
        self.assertIn("&quot;\"", escape_html('"'))
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_markdown -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `markdown.py`**

Line-based block parser (fenced code, ATX headings, unordered and ordered lists, blockquotes, paragraphs); inline pass on escaped text for code spans, bold, italic, links; escape everything first and only emit whitelisted tags. No raw HTML pass-through, no images, no `javascript:`/relative URLs (render as plain text).

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_markdown -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/markdown.py tests/test_markdown.py
git commit -m "feat: add safe Markdown renderer for hover and docs"
```

---

### Task 12: Three-column HTML report and assets (`render.py`, `assets/`)

**Files:**
- Create: `lsp_workbench/render.py`, `lsp_workbench/assets/style.css`, `lsp_workbench/assets/app.js`, `tests/test_render.py`

**Interfaces:**
- Produces:
  - `def render_report(file_report: dict[str, Any], *, state: dict[str, Any] | None = None, rendered_reports: Mapping[str, str] | None = None, output_relative: str | None = None, bundle_title: str = "LSP Workbench") -> str`. `rendered_reports` maps workspace-relative source paths to report-relative HTML paths for the current run; `output_relative` is the current report's path relative to the output root; links use `os.path.relpath(target, start=os.path.dirname(output_relative)) + "#L<line+1>"`.
  - `state`: `{"mode": "all"} | {"mode": "selection", "line": int, "character": int, "method": str | None, "action": int | None}` or None.
  - HTML structure: `<main class="lsp-report" data-state="selection|all|default">`, three `<section class="column column-left|column-middle|column-right">`; stable hooks: `data-section="symbols|diagnostics|capabilities|summary|lenses|inlays|links|colors|folding|workspace-symbols|details"`; markup classes `line`, `tok`, `st-<type>`, `sm-<modifier>`, `diag`, `code-action`, `code-lens`, `inlay-hint`, `loc-link`; embedded `<script id="lsp-data" type="application/json">` and `<script id="lsp-state" type="application/json">`; inline `<style>` and `<script>` (contents of assets); links to other reports relative to current output path + `#L<line+1>`.

- [ ] **Step 1: Write the failing tests**

Build a fixture helper `sample_report()` in `tests/test_render.py` (source `"class A {\n  int size;\n}"`, atoms, semantic tokens keyword/variable, one diagnostic `message: "bad <script>alert(1)</script>"` on line 1, one code action, one lens, one inlay hint, hover probe result with markdown, definition location in workspace and outside, document results, capabilities, summary, truncated false).

```python
class RenderTest(unittest.TestCase):
    def test_three_columns_static_without_js(self):
        html = render_report(sample_report())
        for cls in ("lsp-report", "column-left", "column-middle", "column-right"):
            self.assertIn(cls, html)
        self.assertIn('data-section="symbols"', html)
        self.assertIn('data-section="diagnostics"', html)
        self.assertIn('data-section="capabilities"', html)
        self.assertIn('class="tok st-keyword"', html)
        self.assertIn('class="diag', html)
        self.assertIn('class="code-action"', html)
        self.assertIn('class="code-lens"', html)
        self.assertIn('class="inlay-hint"', html)

    def test_baked_selection_and_show_all(self):
        html = render_report(sample_report(), state={"mode": "selection", "line": 1, "character": 6,
                                                     "method": "textDocument/hover", "action": None})
        self.assertIn('data-state="selection"', html)
        self.assertIn("hover docs", html)  # server-rendered hover content in right column
        all_html = render_report(sample_report(), state={"mode": "all"})
        self.assertIn('data-state="all"', all_html)
        self.assertIn("p:000001", all_html)

    def test_escaping_and_json_embed(self):
        html = render_report(sample_report())
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        data = html.split('<script id="lsp-data" type="application/json">', 1)[1].split("</script>", 1)[0]
        self.assertNotIn("</script>", data)
        self.assertIn("\\u003c", data)

    def test_locations_and_cross_report_links(self):
        html = render_report(sample_report(), rendered_reports={"A.java": "A.java.html"},
                             output_relative="Demo.java.html")
        self.assertIn('href="A.java.html#L2"', html)
        self.assertIn('href="sub/B.java.html#L1"', render_report(
            sample_report(), rendered_reports={"sub/B.java": "sub/B.java.html"},
            output_relative="dir/A.java.html"))
        html2 = render_report(sample_report(), rendered_reports={})
        self.assertNotIn('href="A.java.html#L2"', html2)
        self.assertIn("outside/B.java", html2)

    def test_action_selection_details_and_determinism(self):
        html = render_report(sample_report(), state={"mode": "selection", "line": 1, "character": 6,
                                                     "method": None, "action": 0})
        self.assertIn("Add name", html)
        self.assertIn("old", html)
        self.assertEqual(html, render_report(sample_report(), state={"mode": "selection", "line": 1,
                          "character": 6, "method": None, "action": 0}))

    def test_assets_inline_no_external(self):
        html = render_report(sample_report())
        self.assertNotIn("<link", html)
        self.assertNotIn('<script src=', html)
        self.assertNotIn("http://", html.split("<style>")[1].split("</style>")[0])

    def test_utf16_source_mapping_and_truncation_warning(self):
        # Define sample_report_with_emoji() in tests/test_render.py as a copy of sample_report()
        # with text "a = 😀foo\n", atoms [foo], semantic_tokens with keyword at (0, 6) length 3,
        # one diagnostic over (0, 6)-(0, 9) and a hover probe at (0, 6). Rendered line text
        # reassembles exactly "a = 😀foo"; the keyword token span wraps "foo"; the diagnostic wraps "foo".
        report = sample_report_with_emoji()
        html = render_report(report)
        self.assertIn("a = 😀foo", html)
        self.assertRegex(html, r'<span class="tok st-keyword[^"]*" data-pos="0:6"[^>]*>foo</span>')
        self.assertIn('data-truncated="true"', render_report(dict(report, truncated=True,
                      summary={**report["summary"], "truncated": True})))
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_render -v`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `render.py`, `assets/style.css`, `assets/app.js`**

- `render.py`: read assets via `importlib.resources.files("lsp_workbench") / "assets" / ...`; build source lines with `LineIndex`, overlay semantic tokens (UTF-16 ranges → Python offsets via `LineIndex`) and atoms as `tok` spans (`data-pos`, `data-offset`, classes `st-<type>` + `sm-<mod>`); split lines on token boundaries so diagnostics (`diag diag-<severity>`, `data-severity`) wrap ranges, action chips (`button.code-action data-action-index data-probe`) at affected lines, lenses (`span.code-lens`), inlay hints (`span.inlay-hint`); escape all text. Left column: file/server heading, symbol tree (nested `<ul>` from documentSymbol normalized), diagnostics list, lenses, inlays, links, colors, folding, workspace symbols, request summary, capabilities table (advertised/probed, advertised/not probed via `unprobed` list stored in report, not advertised). Right column: for baked selection/match, render probe header + per-method sections (hover via `render_markdown`, locations with `loc-link` and snippets, completion/signature/references lists, edit previews `<pre>`); for action state render action title/kind/edit preview; for all state render every probe grouped by probe with method sections; for default render short instructions + summary. Bake state JSON sorted keys; escape JSON for `<script>` (`<`→`\u003c`, `>`→`\u003e`, `&`→`\u0026`, U+2028/2029). Cross-links use `rendered_reports` (workspace-relative source path → report-relative HTML path for the current run) and `output_relative` (current report path relative to the output root): `href = os.path.relpath(target_report, start=os.path.dirname(output_relative)) + "#L" + line + 1`; when a target is absent from `rendered_reports`, render its snippet/path without a link. Settings `data-truncated="true"` and a truncation notice in the summary when `file_report["truncated"]` is true.
- `app.js`: `const DATA = JSON.parse(document.getElementById("lsp-data").textContent); const STATE = JSON.parse(...);`; click listeners on `[data-pos]` and `[data-action-index]`; rebuild right column from DATA (using safe DOM APIs, never `innerHTML` with server strings); hover/click action chip/loc link; update `location.hash` (`#pos=line:char&method=...&action=...`); initial selection from STATE then hash; mode=all toggle; no external resources.
- `style.css`: three-column CSS grid (left 280px, middle 1fr, right 380px), sticky headers, monospace source, token/semantic classes for common LSP token types (`keyword`, `string`, `comment`, `number`, `variable`, `parameter`, `property`, `function`, `method`, `class`, `interface`, `type`, `typeParameter`, `enum`, `enumMember`, `namespace`, `operator`, `regexp`, `decorator`, `macro`, `event`, `label`, `modifier`), diagnostic severity underline/marker colors, action chip styles, light fixed theme; no external fonts/imports.
- Commit.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_render -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/render.py lsp_workbench/assets tests/test_render.py
git commit -m "feat: render three-column HTML report with inline decorations"
```

---

### Task 13: CLI `render` and `servers`, state selection, screenshots (`cli.py`)

**Files:**
- Modify: `lsp_workbench/cli.py`
- Create: `tests/test_cli.py`

**Interfaces:**
- Produces:
  - `main(argv: list[str] | None = None) -> int`.
  - `build_parser() -> argparse.ArgumentParser` with `servers` and `render` subcommands; `render` flags per spec (`--server`, `--server-cmd`, `--language-id`, `--root`, `--config`, `--init-options`, `--settings`, `--out`, `--timeout`, `--concurrency`, `--max-probes`, `--diagnostics-wait-ms`, `--registration-wait-ms`, `--external-snippets`, `--show-all`, `--select`, `--position`, `--method`, `--action`, `--action-at`, `--screenshot`, `--chrome`, `--viewport`, `--raw-json`, positional `files`).
  - `parse_state(args) -> dict[str, Any] | None`; `find_chrome(explicit: str | None) -> str | None`; `take_screenshot(html_path: Path, png_path: Path, chrome: str, viewport: str) -> None`; `parse_position(text: str) -> tuple[int, int]`.
  - State rules: `--show-all` conflicts with selection flags (exit 2); `--select METHOD@LINE:COL` requires method and position; `--position L:C` requires `--method` unless `--action` given; `--action INDEX|TITLE` needs an anchor (`--action-at L:C` or `--position`); invalid formats → exit 2.

- [ ] **Step 1: Write the failing tests** (subprocess tests using `sys.executable -m lsp_workbench`, temp workspace with `Demo.java` and `Diagnostics.java`, fake server config written via `tests/raw_lsp.write_config`, a temp TOML preset `[servers.fake] command = [sys.executable, "<abs tests/fake_lsp.py>"] language_id = "java"` and env `FAKE_LSP_CONFIG`)

```python
class CliTest(unittest.TestCase):
    def run_cli(self, *args, **kw):
        return subprocess.run([sys.executable, "-m", "lsp_workbench", *args], cwd=ROOT, capture_output=True, text=True, **kw)

    def test_servers_lists_presets(self):
        proc = self.run_cli("servers")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("jmltk", proc.stdout)
        self.assertIn("jmltk-lsp", proc.stdout)

    def test_render_writes_html_and_raw_json(self):
        # create workspace, config, fake env
        proc = self.run_cli("render", "--server", "fake", "--root", str(root), "--out", str(out),
                            "--config", str(cfg), "--raw-json", str(raw), str(demo),
                            env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((out / "Demo.java.html").exists())
        html = (out / "Demo.java.html").read_text()
        for marker in ("column-left", "column-middle", "column-right", "lsp-data"):
            self.assertIn(marker, html)
        self.assertNotIn(str(root), html)
        data = json.loads(raw.read_text())
        self.assertNotIn(str(root), json.dumps(data))
        self.assertEqual(raw.read_text(), run_again(...))

    def test_state_flags_baked(self):
        # --show-all -> data-state="all"; --select textDocument/hover@1:2 -> data-state="selection";
        # --action 0 --action-at 1:2 -> action details; conflicting flags -> exit 2

    def test_exit_codes(self):
        # no args 2; outside-root file 2; unknown server 2; missing server command 3;
        # --screenshot without chrome 5; with fake chrome script that writes the file and
        # records argv -> 0, file exists, argv contains --headless=new and file:// URL
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `.venv/bin/python -m unittest tests.test_cli -v`
Expected: FAIL — CLI handlers incomplete.

- [ ] **Step 3: Implement `cli.py`**

Wire argparse per interface; `servers` prints `name<TAB>command` lines (built-ins + config presets, sorted by name) and returns 0. `render`: load presets; resolve server (ConfigError → stderr + 2); validate `files` non-empty and each `Path.resolve()` is under root.resolve() (2); parse `--init-options`/`--settings` JSON (2 on error); build `SweepConfig`; create `LspSession`; `asyncio.run(run)` that starts the session, calls `run_sweep`, stops the session in `finally`; if start raises `LspStartError` → stderr + 3; if `server_failed` → still write reports, exit 3 after writing? Per design exit codes: crash mid-sweep → write partial reports and exit 3 (document; design says exit 3 server failed; tests assert); write each file's HTML to `out / relative_path + ".html"`; compute `rendered_reports` mapping workspace-relative path → report-relative output path for all rendered files (use `os.path.relpath`); state built from flags and validated; write `--raw-json` (whole run: `{"files": [...], "state": ...}`? design `--raw-json` dumps dataset; define `{"files": [file_reports...]}` sorted keys, scrubbed, `json.dumps(..., sort_keys=True, indent=2)`; test checks); `--screenshot`: requires exactly one file (already validated; else 2); find Chrome (`--chrome`, `CHROME` env, `chromium`, `google-chrome`, `chrome` via `shutil.which`; explicit path must exist/executable) else stderr + 5; run subprocess `[chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={w},{h}", f"--screenshot={png}", html_path.resolve().as_uri()]`, check returncode == 0 and png exists else 5; print summary to stderr (files rendered, requests ok/error/timeout/not-advertised counts, output dir); stdout stays empty; return 0 (or 3 on server_failed). Also `--help` works.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/python -m unittest tests.test_cli -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add lsp_workbench/cli.py tests/test_cli.py
git commit -m "feat: wire render/servers CLI with state selection and screenshots"
```

---

### Task 14: Real-server integration test, README, final verification

**Files:**
- Create: `tests/test_integration_jmltk.py`
- Modify: `README.md`

**Interfaces:**
- Integration test skips unless `JMLTK_LSP` points to an executable `jmltk-lsp` (or `shutil.which("jmltk-lsp")` exists).

- [ ] **Step 1: Write the integration test**

```python
# tests/test_integration_jmltk.py
import os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JMLTK = os.environ.get("JMLTK_LSP") or shutil.which("jmltk-lsp")

@unittest.skipUnless(JMLTK and Path(JMLTK).is_file(), "jmltk-lsp not available (set JMLTK_LSP)")
class JmltkIntegrationTest(unittest.TestCase):
    def test_render_example_with_hover_selection(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d) / "ws"; ws.mkdir()
            (ws / "Example.java").write_text(
                "public class Example {\n"
                "    /*@ requires capacity > 0; @*/\n"
                "    public Example(int capacity) {}\n"
                "}\n")
            out = Path(d) / "out"
            proc = subprocess.run(
                [sys.executable, "-m", "lsp_workbench", "render", "--server", "jmltk",
                 "--root", str(ws), "--out", str(out),
                 "--select", "textDocument/hover@1:8", str(ws / "Example.java")],
                cwd=ROOT, capture_output=True, text=True,
                env=os.environ | {"JMLTK_LSP": JMLTK})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            html = (out / "Example.java.html").read_text()
            self.assertIn("requires clause", html)
            self.assertIn("column-right", html)
```

(Line 1 is 0-based; `requires` starts at character 8 after four spaces plus `/*@ `. The test asserts the hover docs appear in the report.)

- [ ] **Step 2: Run the integration test with the real server**

Run: `JMLTK_LSP=/home/local/weigl/oc-trees/lsp-hardening/tools/cli/build/install/jmltk/bin/jmltk-lsp .venv/bin/python -m unittest tests.test_integration_jmltk -v`
Expected: PASS; without the env var it is skipped.

- [ ] **Step 3: Update `README.md`**

Sections: what it is, requirements (Python 3.14, `pygls`, optional `CHROME`/JMLtk), install (`.venv`), `lspwb servers`, `lspwb render` examples (preset, `--server-cmd`, `--select`, `--show-all`, `--action`, `--screenshot`, `--raw-json`), TOML config example, `--max-probes` default 2000 / 0 unlimited, test commands, license GPL-3.0-or-later.

- [ ] **Step 4: Run the full suite and final verification**

Run: `.venv/bin/python -m unittest discover -s tests -v`
Expected: all tests PASS (Chrome and JMLtk tests skipped when absent/not configured).

Run: `.venv/bin/python -m unittest tests.test_integration_jmltk -v` with `JMLTK_LSP` set to the JMLtk built server.
Expected: PASS.

Run a smoke render: `.venv/bin/lspwb --help` and `git status --short` (only intended files).
Expected: exit 0, clean intended tree.

- [ ] **Step 5: Commit**

```bash
git add tests/test_integration_jmltk.py README.md
git commit -m "test: add optional JMLtk integration test and document usage"
```

---

## Notes for the implementer

- Always run tests from the repo root with the venv Python; `tests/` is a package (`tests/__init__.py`), use `python -m unittest tests.test_x -v`.
- Inspect the installed pygls 3.x API when wiring `client.py` (feature handler registration, `protocol.send_request`/`notify`, converter); the tests define the required behavior. Keep pygls types inside `client.py`/`plan.py`; model/render/cli consume plain dicts.
- Every task leaves the suite green; do not skip the failing-test step.
- Never write to repositories or files outside the output directory; never execute LSP commands/edits.
- Keep timings out of every artifact; stderr summary may include elapsed time.
