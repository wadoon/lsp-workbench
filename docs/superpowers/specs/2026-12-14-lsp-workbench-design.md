# LSP Workbench — Design

Status: approved with revisions (see Calls made)
Date: 2026-12-14
Project location: `/home/local/weigl/lsp-workbench`
Reference: [microsoft/multilspy](https://github.com/microsoft/multilspy) (model for server presets) and [pygls](https://github.com/openlawlibrary/pygls) (the chosen LSP client library)

## Intent and why

A standalone, server-agnostic workbench for exercising a Language Server Protocol server and turning
one run into a static, reviewable HTML report per source file.

The primary use is testing and inspecting an LSP server (first target: JMLtk). Today that needs an
editor, is hard to reproduce, and shows one request at a time. The workbench instead:

- starts a configured LSP server (any command, plus built-in presets),
- opens workspace files and sends an **exhaustive sweep** of the requests the server advertises,
  at every token and across the whole document,
- writes one self-contained HTML file per source file with three linked columns:
  global document structure/analyses, the syntax-highlighted source with inline decorations, and the
  details of the token or action selected (or every probe, for `--show-all`),
- resolves returned URIs to readable locations and snippets,
- lets the CLI bake a selected position/method/action (or "show all") into the page so headless
  Chrome can render deterministic snapshots for tests.

It is both a human inspection tool and a deterministic artifact generator for CI/visual tests.

## Goals

1. Launch arbitrary LSP servers over stdio from a preset or an explicit command, with language id,
   workspace root, initialization options and settings.
2. Speak JSON-RPC correctly (framing, initialize/initialized, capability tracking, server-to-client
   requests, push diagnostics, cancellation, clean shutdown).
3. Open files (Full sync), send an exhaustive, capability-gated request sweep, never apply edits or
   execute commands, and record every outcome (ok, JSON-RPC error, timeout, not advertised).
4. Produce one standalone HTML file per source file (no network resources, inline CSS/JS/data).
5. Three-column layout: left = global document structure and analyses; middle = highlighted source
   with diagnostics, code actions, code lenses, inlay hints and semantic tokens inline; right =
   details of the selected token/action, or all results.
6. Interactive token/action selection updates the right column without a server.
7. Resolve locations (`file://` URIs) to workspace-relative paths with line/column, target snippet,
   and links to generated reports when available.
8. CLI state selection for static rendering: `--show-all`, a chosen method at a position, a chosen
   code action; state is server-rendered into the HTML as well as baked for the JS; optional
   headless-Chrome screenshot helper.
9. Deterministic output suitable for golden tests (stable ordering, no timestamps, relative paths).
10. Safe rendering of server-supplied text (no raw HTML/script execution).

## Non-goals

- Applying edits, renaming, formatting files, or running `workspace/executeCommand`.
- A live local web server, WebSocket transport, or editor plugin.
- Installing or downloading language servers; the user supplies the command. No network access at
  run time.
- Full LSP coverage of workspace-level or multi-root features; the method registry is extensible and
  unprobed server capabilities are reported honestly.
- Incremental text synchronization (Full sync only).
- Binary files, notebooks, or non-file URIs.
- A full Markdown implementation; hover/docs use a safe subset renderer.

## Anti-goals (failure conditions)

- One failing/timing-out request aborts or hangs the run.
- Server-provided Markdown/HTML can inject scripts or styles into the report.
- Output changes between identical runs, breaking diffs/snapshots.
- Unsupported methods are shown as "no result" instead of "not advertised".
- The page is empty without JavaScript; the source, structure and global analyses must be static
  HTML.

## Constraints

- Python 3.14 (`requires-python >=3.14`); no headless Chrome/Chromium/Playwright is installed on
  this machine.
- Dependencies: `pygls` 3.x (with its transitive `attrs`, `cattrs`, `lsprotocol`) for the LSP
  client; no Pygments; everything else standard library. No build step; flat package so
  `python3 -m lsp_workbench` works from a checkout.
- Highlighting comes from the server's semantic tokens; there is no bundled syntax highlighter.
- License: GPL-3.0-or-later (pygls is Apache-2.0, compatible with GPLv3).
- No HTTP server anywhere: the tool writes static files only; Chrome screenshots load `file://`
  URLs.
- Single HTML per file; UTF-16 LSP positions (default negotiated encoding); stdio JSON-RPC.
- Deterministic artifacts; tests runnable without Chrome and without the JMLtk server (optional
  integration tests when present).

## Approaches considered and chosen

| Choice | Alternatives | Decision |
|---|---|---|
| Probe selection | scenario file, hybrid | **A — exhaustive sweep**: word/number atoms (punctuation skipped) + document/range requests, capability-gated. Slow and large on real files, but nothing to author and matches "send all possible requests". |
| Client layer | own thin client, multilspy | **pygls 3.x**: `BaseLanguageClient`/`JsonRPCClient` over stdio, typed LSP methods plus generic JSON-RPC, capability objects and feature handlers for server-to-client requests. multilspy's high-level API is too fixed for arbitrary method sweeps. |
| Highlighting | Pygments, LSP semantic tokens | **LSP semantic tokens** (user choice): colours derive from the server's semantic-tokens legend; no second highlighter; plain source when the server offers none. |
| Rendering | static HTML+JS, client-side app over JSON, live local server | **Static HTML + embedded data + vanilla JS**: one self-contained file, meaningful without JS, deterministic, headless-Chrome-friendly; JS adds token/action selection. |

## Layout sketch

```
┌──────────────────────┬──────────────────────────────────────────┬─────────────────────────────┐
│ LSP WORKBENCH        │ Demo.java                                │ token 6:9  "requires"       │
│ jmltk · java          │  1  public class Demo {                  │ ─ hover ─────────────────── │
│                       │  2      //@ public model int size;       │ ## requires clause          │
│ Document structure    │ ...                                      │ ...documentation...         │
│  ▸ Demo               │  6   /*@ requires capacity > 0;  ⚑2  ▸ Add│ ─ definition ────────────── │
│    ▸ Demo()           │  7       @ ensures size == 0;            │ (none / path:line shown)    │
│    ▸ push()           │  8       @ ensures elements.length...    │ ─ references ────────────── │
│    ▸ pop()            │ ...                                      │ Demo.java:15:8 …            │
│ Diagnostics (2)       │         ▲ diagnostic underline, lens,    │ ─ completion (42) ───────── │
│ Code lenses / links   │           inlay hints, action chips      │ …                           │
│ Request summary       │                                          │ ─ errors / timeouts ─────── │
│ Capabilities          │                                          │                             │
└──────────────────────┴──────────────────────────────────────────┴─────────────────────────────┘
```

## Design

### 1. CLI and configuration

Console entry point `lspwb` (also `python3 -m lsp_workbench`).

```
lspwb servers
lspwb render [--server NAME | --server-cmd "CMD ..."] [--language-id ID] [--root DIR]
             [--config FILE] [--init-options JSON] [--settings JSON]
             [--out DIR] [--timeout SECS] [--concurrency N] [--max-probes N]
             [--diagnostics-wait-ms MS] [--registration-wait-ms MS]
             [--external-snippets]
             [--show-all | --select METHOD@LINE:COL | --position LINE:COL --method METHOD
              | --action INDEX|TITLE [--action-at LINE:COL]]
             [--screenshot FILE.png] [--chrome PATH] [--viewport WxH]
             [--raw-json FILE]
             FILE...
```

- Defaults: `--out ./lsp-report`; per-file output mirrors the workspace-relative path with `.html`
  appended (`src/Demo.java` → `lsp-report/src/Demo.java.html`); `--timeout 10`;
  `--concurrency 1`; `--max-probes 2000` (0 = unlimited); `--diagnostics-wait-ms 1500`;
  `--registration-wait-ms 500`; external snippets off; viewport `1440x900`.
- Input files must be inside `--root` (otherwise usage error, exit 2); the output path is derived
  from their workspace-relative path. `--screenshot FILE.png` requires exactly one input file
  (multiple inputs → usage error, exit 2).
- Config `lsp-workbench.toml` (or `--config`):

  ```toml
  [servers.jmltk]
  command = ["jmltk-lsp", "--stdio"]
  language_id = "java"
  extensions = [".java", ".jml"]
  root_markers = ["jmlproject.json", ".git"]
  initialization_options = {}
  settings = {}
  ```

  A built-in `jmltk` preset ships with the same shape (command resolved from `JMLTK_LSP`, else
  `jmltk-lsp` on `PATH`). `--server-cmd` creates an ad-hoc server (`language_id` defaults to
  `plaintext`, or is required). Presets are listed by `lspwb servers`.
- Exit codes: 0 rendered (per-request failures are recorded, not fatal); 2 usage/config; 3 server
  failed to start/initialize; 4 no files matched; 5 screenshot requested but Chrome failed/missing.
- Progress and a one-line summary go to stderr; stdout is reserved for nothing (report paths printed
  on stderr or with a quiet flag).

### 2. LSP client (pygls)

`client.py` wraps pygls 3.x (`pygls.lsp.client.BaseLanguageClient` / `pygls.client.JsonRPCClient`
with `lsprotocol` types) over stdio. `client.start_io(command, *args)` runs on an asyncio event
loop that the CLI drives with `asyncio.run`. The library owns JSON-RPC framing, request/response
correlation, notification dispatch, typed LSP methods and the client capability structures.

- Startup: spawn the command with cwd = workspace root; `initialize` with client capabilities:
  workspace configuration/workspaceFolders, hover markdown, completion snippets off,
  hierarchical documentSymbol, codeAction literal + dataSupport, semanticTokens, diagnostic,
  inlayHint, codeLens, publishDiagnostics (relatedInformation, tagSupport),
  general.positionEncodings = `["utf-16"]`. Wait for the result (timeout); send `initialized`.
- Server-to-client requests via pygls feature handlers: `workspace/configuration` → configured
  settings list; `workspace/workspaceFolders` → the root; `window/workDoneProgress/create` →
  null; `client/registerCapability` / `unregisterCapability` → null and record registration
  events; `window/showMessageRequest` → null; `workspace/applyEdit` → `{"applied": false}`
  (never applied); unknown requests → JSON-RPC `-32601`.
- Notifications: `textDocument/publishDiagnostics` collected per URI (latest version wins);
  `window/logMessage`, `window/showMessage` into the run log; `workspace/*/refresh` recorded;
  `$/progress`, `telemetry/event` ignored.
- Capabilities: snapshot the initialize result (`client.server_capabilities`), overlaid with
  dynamic `registerCapability` / `unregisterCapability` events (per method and document selector;
  non-textDocument registrations ignored). After `initialized`, wait for registration quiescence —
  no incoming message for 250 ms, capped by `--registration-wait-ms` (default 500 ms), at least
  one event-loop turn — apply the overlay, snapshot for planning. The plan is then **frozen**:
  registrations arriving during the sweep are logged only.
- Requests: typed pygls client methods where available, generic protocol requests otherwise,
  wrapped in an outcome helper: `asyncio.wait_for(timeout)` around each call; JSON-RPC errors
  captured as `Error(code, message, data)`; timeouts send `$/cancelRequest` and become `Timeout`;
  methods not in the frozen capability snapshot are never sent and recorded as `NotAdvertised`.
  No outcome raises into the sweep.
- Per file: `didOpen` (Full sync, language id from preset) → diagnostics barrier (below) → sweep
  → `didClose`. One server session per invocation, reused across files in deterministic order.
- Shutdown: `shutdown` request, `exit` notification, wait, terminate/kill fallback.

### 3. Text positions and probe grid

`text.py`: UTF-16 position mapping. Lines split on `\n` with `\r` stripped for line length; converts
Python character offsets ↔ LSP `(line, character)` in UTF-16 code units (surrogate pairs count as
two), clamping. Range helpers.

`tokens.py`:
- No lexer dependency: scan the raw text with a regex for **atoms** — runs of Unicode word
  characters (`\w+`), kind word or number (all digits). Whitespace and punctuation are skipped and
  are not probes. Words inside comments and strings are found by the same scan, so JML keywords
  (`requires`, `ensures`, `forall`, `result`) and identifiers in comments become probes.
- Probe positions = start offset of every atom (deduplicated), unioned with the start positions of
  the server's decoded semantic tokens when the server provides them.
- Probe ranges = every atom's `[start, end)`, plus every diagnostic range and the whole-document
  range.
- Each atom carries `text`, offset range, UTF-16 start/end and kind (word/number). Rendering
  classes come from the server's semantic tokens, not from the atomizer.
- `--max-probes N` (default 2000; 0 = unlimited) caps the first N atoms by offset; that cap applies to **all** atom-derived
  probes: position probes, range probes (`codeAction`, `rangeFormatting`), the atom text used for
  workspace-symbol queries, and the batched `selectionRange` positions. The report records the
  total atom count, the number of probes actually issued, and `truncated: true` when capped.
- Diagnostics barrier (per file): after `didOpen`, collect push diagnostics until no new message
  for 250 ms, bounded by `--diagnostics-wait-ms` (default 1500 ms). If `diagnosticProvider` is
  advertised, send one pull `textDocument/diagnostic` request afterwards. The combined snapshot
  (push items + pull items, deduplicated) is **frozen** before the sweep starts; code-action probe
  contexts use this frozen set, and push diagnostics arriving after the barrier are ignored (not
  included in the report).

### 4. Capability-gated request plan

`plan.py` holds one registry table of LSP methods. Each entry declares: method, server capability
path, probe kind (document / position / range / workspace), parameter builder, result normalizer,
UI category and label. Only methods whose capability is advertised are sent; the rest are recorded
as `NotAdvertised` and shown as such. Advertised capabilities that have no registry entry are listed
in the left column as "not probed".

| Probe kind | Methods (when advertised) |
|---|---|
| position | `hover`, `definition`, `declaration`, `typeDefinition`, `implementation`, `references` (`includeDeclaration: true`), `documentHighlight`, `completion`, `signatureHelp`, `prepareRename`, `rename` (new name = atom text, preview only), `linkedEditingRange` |
| range | `codeAction` (one per probe range with overlapping diagnostics in `context.diagnostics`; additionally one per diagnostic range), `rangeFormatting` (options `tabSize=4, insertSpaces=true`, preview) |
| document | `documentSymbol`, `diagnostic` (pull, `previousResultId: null`), `semanticTokens/full`, `foldingRange`, `codeLens`, `documentLink`, `inlayHint` (whole-file range), `formatting` (preview), `documentColor` |
| resolve | `codeLens/resolve`, `inlayHint/resolve`, `documentLink/resolve` for each returned item when the server advertises resolveProvider |
| workspace | `workspace/symbol` once per distinct identifier atom text (deduplicated, deterministic order) |

Never sent: `workspace/executeCommand`, `workspace/applyEdit` (answered applied=false only),
anything that writes files. Edits from rename/formatting/code actions are normalized as previews.

The plan is built once from the frozen capability snapshot and atom list; it is not recomputed if
dynamic registrations arrive later. Sweep order is deterministic: document-level methods in fixed
table order (after the diagnostics barrier), then probes by ascending offset, then position/range
methods in table order, then resolve calls in result order, then workspace queries for distinct
identifier atoms (first N atoms under `--max-probes`) sorted by text. With `--concurrency > 1`,
results are stored by key so output order is unchanged.

### 5. Collected model and normalization

`sweep.py` executes the plan; `model.py` normalizes results into JSON-friendly structures:

- `FileReport`: path, workspace-relative path, URI, language id, text, server
  (name/command/initialize result/capabilities/log), atoms/probes with per-method outcomes,
  document outcomes, workspace outcomes, frozen diagnostics (push and pull, with the barrier
  used), request summary (ok/error/timeout/not-advertised counts — **no timings**), truncation
  flag (total/issued counts), baked state.
- Outcome: `{status, result | error}` (no timing) with normalized result types:
  - Hover → markdown/plaintext + optional range.
  - Locations (`Location`, `Location[]`, `LocationLink[]`) → resolved
    `{workspace_relative, path, uri, line, character, end_line, end_character, snippet, readable}`
    for files inside the workspace root; `snippet` comes from the opened buffer or the file on
    disk with a few context lines. Locations outside the root are resolved to an absolute path
    (and `file://` URI) with line/column but **no file is read and no snippet is included** by
    default; `--external-snippets` opts into reading readable external files. Non-file URIs keep
    the raw URI only.
  - References, document highlights, diagnostics, code lenses, inlay hints, document links,
    document colors, folding ranges, document/workspace symbols, completion lists, signature help,
    selection ranges, semantic tokens (decoded with the server legend), edits (rename, formatting,
    code actions) as previews.
  - Code actions/commands: title, kind, preferred flag, diagnostics, edit preview (target file,
    range, old text, new text/insertion/snippet), command id/args; `data` kept for reference.
  - `selectionRange` is sent once with all probe positions.
- `markdown.py`: safe subset renderer (headings, paragraphs, fenced code, inline code, emphasis,
  lists, links with http/https only, line breaks); all HTML escaped first, no raw HTML/scripts,
  no remote images.

### 6. HTML report

`render.py` + inline `assets/style.css`, `assets/app.js`. One file per source:
doctype, inline CSS, the three columns, embedded `<script type="application/json" id="lsp-data">`
(data escaped so it cannot close the script), inline JS.

Fixed light theme (deterministic screenshots; CSS variables).

**Left column — global structure and analyses**
- File/server heading (path, language, server name).
- Document symbol tree (collapsible, from `documentSymbol`, fallback to `workspace/symbol` matches);
  clicking a symbol scrolls/selects the source position.
- Diagnostics list (push + pull, deduplicated by range/severity/message/source; severity icon,
  message, `path:line:col`); clicking selects the range.
- Code lenses, inlay hints, document links, folding ranges, document colors, workspace symbols,
  semantic-token summary.
- Request summary (counts, failures/timeouts, truncation warning) and a capabilities table
  (advertised/probed, advertised/not probed, not advertised).

**Middle column — source with inline decorations**
- Line-number gutter and source highlighted from the server's decoded semantic tokens: the
  `semanticTokens/full` legend maps token types and modifiers to CSS classes over UTF-16 ranges;
  unknown types fall back to plain text. If the server offers no semantic tokens (or returns
  none), the source is plain text with decorations. Every atom is a selectable span
  (`data-pos="line:col"`, `data-offset`), preserving copyable text.
- Inline decorations, all present in static HTML:
  - diagnostics: underlined range with severity class and gutter marker;
  - code actions: inline chips at the affected range/line (title or count; all expanded with
    `--show-all`), clicking selects the action;
  - code lenses: inline label at the lens range;
  - inlay hints: inline hint text at the position;
  - selected/reference/definition highlights: classes toggled by JS or baked state.
- All server-derived text escaped.

**Right column — details**
- Default: instructions plus a baked selection if any; with `--show-all`, every probe's outcomes
  grouped by probe (collapsible per method; empty/not-advertised/error/timeout all visible).
- Selected token: `path:line:col`, token text, then one section per probed method (tabs or stacked
  collapsible sections; default method = baked selection or first non-empty in
  hover → definition → declaration → typeDefinition → implementation → references → …); each
  section shows the rendered result or error/timeout/not-advertised. Hover renders Markdown;
  locations render `path:line:col` links (workspace-relative, title with full path), target
  snippets, and links to the generated report page + line anchor only when the target file is in
  the **current render set** (never based on files that happen to exist in `--out` from earlier
  runs);
  completion/signature/references lists render readably; edits render as an old/new preview.
- Selected code action: title, kind, diagnostics, edit preview per file/range with old/new text,
  command id/args (never executed), and a link back to its probe.
- Static fallback: the baked selection (or show-all) is rendered server-side into the right column,
  so the page is complete without JS; JS re-renders on interaction.

**Interaction (`app.js`)**
- Click an atom → select the probe, highlight it, update the right column, update `location.hash`
  (`#pos=line:col&method=...`).
- Click an inline action chip, lens, diagnostic, symbol-tree entry, or diagnostic-list row →
  select it/scroll to the source.
- `--show-all` bakes mode=all; a toolbar toggle can switch between "selected" and "all" views.
- Initial state: baked `window.__LSP_STATE__` (from CLI), then URL hash if present; no JS dependency
  for the baked state.

### 7. CLI-driven static rendering and Chrome

- `--show-all`: server-renders all inline decorations expanded and the right column with every
  probe's outcomes; sets state mode=all.
- `--select METHOD@LINE:COL` or `--position LINE:COL --method METHOD`: bakes the probe/method
  selection; server-renders that probe in the right column and marks the token.
- `--action INDEX|TITLE` with `--action-at LINE:COL` (or `--action-at` inferred from `--position`):
  selects the matching code action on that probe; bakes action state and renders its details.
- `--screenshot FILE.png`: requires exactly one input file (otherwise exit 2); runs
  `CHROME`/`--chrome` (searched: explicit path, `$CHROME`, `chromium`, `google-chrome`, `chrome`)
  as
  `--headless=new --disable-gpu --hide-scrollbars --window-size=W,H --screenshot=FILE file://<page>`;
  failure → exit code 5. On this machine Chrome is absent, so the HTML + state embedding is the
  tested deliverable; tests skip the Chrome invocation unless `CHROME` is set.
- `--raw-json FILE`: dumps the collected dataset (sorted keys) for tests/debugging.

### 8. Determinism, safety, performance

- Deterministic output: fixed method/probe ordering; no timestamps, timings, run ids, temp paths,
  or random ids in the HTML/`--raw-json`; JSON keys sorted in dumps; paths are workspace-relative;
  cross-report links depend only on the current render set.
- Workspace-path scrubbing: before storing or rendering server-derived strings and data (hover
  Markdown, diagnostic messages, logs, `initialize` result, locations, edit URIs/previews, `data`,
  server log lines), replace occurrences of the workspace root's absolute path and its `file://`
  URI form (longest first, with trailing separator) by the workspace-relative path (`src/A.java`)
  or `.` for the root itself. Applies in HTML and `--raw-json`. Absolute paths outside the
  workspace that the server returns remain as returned (and are not read unless
  `--external-snippets`).
- Apart from path scrubbing and HTML escaping / Markdown sanitizing, server-supplied text is kept
  verbatim; the tool does not scrub timestamps inside server strings. Timing is printed only to
  stderr as a run summary.
- Safety: all server text escaped; Markdown renderer emits only whitelisted tags; JSON embedded in
  `<script>` escapes `<`, `>`, `&`, U+2028/2029; never applies edits/commands; no network; external
  files are not read unless `--external-snippets` is passed; inputs are confined to the workspace
  root.
- Performance: one server process per run; requests have timeouts and `$/cancelRequest`; default
  concurrency 1 (servers may serialize internally), configurable; completion/document-level results
  stored once; sweep progress and estimated probe count printed before starting; `--max-probes`
  guard. Exhaustive sweeps on large files are expected to be slow and large — that is the chosen
  mode; the report states totals and truncation.

### 9. Tests and fixtures

- Unit tests (`unittest`, stdlib): pygls client session lifecycle against the fake server;
  UTF-16 position conversion (CRLF, non-BMP chars); atom scan (word/number atoms, comments/JML
  keywords, punctuation skipped); workspace-path scrubbing (OS path and `file://` URI forms);
  method registry/capability gating and dynamic registration overlay; parameter builders;
  normalization of each result type and semantic-token decoding; Markdown sanitizer
  (script/HTML injection); HTML escaping; state-baking and `--show-all` rendering (parse output
  with stdlib `HTMLParser`); URI resolution with a fake workspace; CLI argument parsing and exit
  codes using a fake server.
- `tests/fake_lsp.py`: a small deterministic LSP server over stdio (pygls server or raw JSON-RPC
  script) with configurable capabilities and fixed responses for every supported method
  (including errors/timeouts/not-advertised cases, push and pull diagnostics, semantic tokens,
  dynamic capability registration).
- Optional integration test against the real `jmltk-lsp --stdio` with `tools/lsp/workspace`-style
  demo files; skipped when the binary is not available (`JMLTK_LSP`).
- Optional Chrome screenshot test; skipped without Chrome. A test asserts the static HTML contains
  the baked selection/render-all content without executing JS.
- Golden tests: deterministic JSON dump and a normalized HTML structure (not brittle whitespace
  snapshots).

### 10. Project layout

```
lsp-workbench/
  pyproject.toml            # name lsp-workbench; requires-python >=3.14; deps: pygls>=3,<4; GPL-3.0-or-later
  LICENSE                   # GPL-3.0-or-later
  README.md
  docs/superpowers/specs/2026-12-14-lsp-workbench-design.md
  lsp_workbench/
    __init__.py  __main__.py  cli.py  config.py
    client.py  text.py  tokens.py  plan.py  sweep.py
    model.py  markdown.py  render.py
    assets/style.css  assets/app.js
  tests/
    fake_lsp.py
    test_client.py test_text.py test_tokens.py test_scrub.py
    test_plan.py test_sweep.py test_model.py test_markdown.py
    test_render.py test_cli.py test_integration_jmltk.py
```

Flat package layout so `python3 -m lsp_workbench` runs from a checkout without installation; the
`pyproject.toml` provides the `lspwb` console script for installed use. License: GPL-3.0-or-later
(user choice; pygls is Apache-2.0).

## Calls made (builder may check)

- Name/entry point: `lsp-workbench`, package `lsp_workbench`, command `lspwb`; location
  `/home/local/weigl/lsp-workbench`; license GPL-3.0-or-later; Python 3.14; client library pygls
  3.x; no Pygments (semantic tokens provide highlighting).
- Fixed light theme for deterministic captures.
- Conservative defaults: concurrency 1, timeout 10 s, diagnostics wait 1.5 s (or pull when
  advertised), `--max-probes 2000` (0 = unlimited).
- `selectionRange` batched over all probe positions; workspace symbols queried per distinct
  identifier atom.
- Advertised capabilities without a registry entry are listed as "not probed", not silently skipped.
- No Chrome on this machine: screenshot support is an optional CLI helper; the baked HTML state is
  the tested static rendering contract.
- Builder-check decisions: timings excluded from artifacts (stderr only); diagnostics snapshot
  frozen before the sweep (push quiescence 250 ms, `--diagnostics-wait-ms` cap, optional pull);
  server text kept verbatim apart from workspace-root path scrubbing; `--max-probes` (default
  2000) caps the first N atoms for every atom-derived probe; inputs must be inside the root,
  snippets/links only for workspace files unless `--external-snippets`; dynamic capability
  registration applied during a quiescence window (`--registration-wait-ms`) before the frozen
  plan; cross-report links only for the current render set; `--screenshot` accepts exactly one
  input file.
- User revisions: Python 3.14, no Pygments (highlighting from LSP semantic tokens), pygls as the
  LSP client library, GPL-3.0-or-later, punctuation atoms skipped in the probe grid, default
  probe cap 2000, workspace-root paths scrubbed from server text, no HTTP server.

## Out of scope for the first build

- Incremental sync, multi-root workspaces, non-stdio transports, server downloads/installation.
- Applying code actions/edits or executing commands.
- Workspace-wide report navigation index (per-file HTML is the deliverable; links between reports
  point at the generated paths when both exist).
- Plugin system for custom analyzers beyond the capability registry.
