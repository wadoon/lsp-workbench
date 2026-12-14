# lsp-workbench

`lspwb` is a server-agnostic Language Server Protocol testing bench. It runs a
configured language server over stdio, opens workspace files, performs an
exhaustive capability-gated request sweep over document and word/number probe
positions, and writes one standalone three-column HTML report per source file:
global structure and analyses on the left, semantic-token-highlighted source
with diagnostics, code actions, lenses, and inlay hints in the middle, and
details for the selected token/action (or every probe with `--show-all`) on the
right.

Reports are static files only — there is no HTTP server, and no external
assets or network access at runtime. Highlighting comes solely from the
server's semantic tokens. Edits and commands are shown as previews and never
applied. Output is deterministic, with workspace-root absolute paths scrubbed
from server-derived text and data.

## Requirements

- Python 3.14+
- `pygls` 3.x (installed as the only runtime dependency; includes `lsprotocol`)
- Optional: Chrome/Chromium for `--screenshot`
- Optional: a language server; `jmltk-lsp` is built in as a preset and used by
  the optional integration test

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

Run with `.venv/bin/lspwb` or `.venv/bin/python -m lsp_workbench`.

## List servers

The built-in `jmltk` preset resolves its command from `$JMLTK_LSP`, falling
back to `jmltk-lsp` on `PATH`. Servers from `lsp-workbench.toml` (or
`--config FILE`) are merged into the list.

```bash
.venv/bin/lspwb servers
.venv/bin/lspwb servers --config path/to/lsp-workbench.toml
```

## Render reports

Preset example (`--root` defaults to the current directory; `--out` defaults to
`./lsp-report`):

```bash
JMLTK_LSP=/path/to/jmltk-lsp .venv/bin/lspwb render \
  --server jmltk --root . --out lsp-report src/Example.java
```

Ad-hoc server command (`--language-id` defaults to `plaintext` for
`--server-cmd`):

```bash
.venv/bin/lspwb render --server-cmd "jmltk-lsp --stdio" --language-id java \
  --root . --out lsp-report src/Example.java
```

Bake a selected method/position, show all probes, or select a code action:

```bash
# selected hover at 0-based line 1, character 8
.venv/bin/lspwb render --server jmltk --root . --out lsp-report \
  --select textDocument/hover@1:8 src/Example.java

# equivalent using --position/--method
.venv/bin/lspwb render --server jmltk --root . --out lsp-report \
  --position 1:8 --method textDocument/hover src/Example.java

# render all probes expanded
.venv/bin/lspwb render --server jmltk --root . --out lsp-report \
  --show-all src/Example.java

# select a code action by index or title at an anchor position
.venv/bin/lspwb render --server jmltk --root . --out lsp-report \
  --action-at 1:8 --action "Add a behavior keyword" src/Example.java
```

Screenshot and raw dataset output:

```bash
# one input file only; uses file:// and headless Chrome
.venv/bin/lspwb render --server jmltk --root . --out lsp-report \
  --select textDocument/hover@1:8 --screenshot report.png \
  --chrome /path/to/chrome --viewport 1440x900 src/Example.java

# dump the collected, sorted raw dataset
.venv/bin/lspwb render --server jmltk --root . --out lsp-report \
  --raw-json lsp-report/raw.json src/Example.java
```

Screenshots require exactly one input file. Chrome is located via `--chrome`,
then `$CHROME`, then `chromium`/`google-chrome`/`chrome` on `PATH`.

Other options: `--config FILE`, `--init-options JSON`, `--settings JSON`,
`--timeout SECS` (default 10), `--concurrency N` (default 1),
`--diagnostics-wait-ms MS` (default 1500), `--registration-wait-ms MS`
(default 500), and `--external-snippets`. Input files must be under `--root`;
output paths mirror workspace-relative paths with `.html` appended.

`--max-probes N` defaults to **2000** and caps the first N atoms for all
atom-derived probes; **0 means unlimited**. The report records the total atom
count, probes issued, and whether truncation occurred.

Locations outside `--root` are reported as absolute paths/URIs with line and
column only: external files are not read and no snippet is included unless
`--external-snippets` is passed. No edit is applied and
`workspace/executeCommand` is never sent.

### Exit codes

- `0` — reports rendered (per-request errors/timeouts are recorded in the report)
- `2` — usage/config error, invalid selection, or output write failure
- `3` — server failed to start/initialize (no reports written), or failed mid-sweep (partial reports are written)
- `4` — no input files matched
- `5` — screenshot requested but Chrome is missing/failed

## Configuration

`lsp-workbench.toml` in the current directory is loaded automatically, or pass
`--config FILE`:

```toml
[servers.jmltk]
command = ["jmltk-lsp", "--stdio"]
language_id = "java"
extensions = [".java", ".jml"]
root_markers = ["jmlproject.json", ".git"]
initialization_options = {}
settings = {}
```

Each `[servers.NAME]` table accepts `command` (list of arguments) and
`language_id` (both required), plus optional `extensions`, `root_markers`,
`initialization_options`, and `settings`.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
JMLTK_LSP=/path/to/jmltk-lsp .venv/bin/python -m unittest tests.test_integration_jmltk -v
```

The JMLtk integration test is skipped unless `JMLTK_LSP` points to an
executable `jmltk-lsp` (or `jmltk-lsp` is on `PATH`). Screenshot tests use a
fake or configured Chrome and do not require Chrome for the full suite.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
