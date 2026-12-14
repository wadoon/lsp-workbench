# lsp-workbench

`lspwb` is a server-agnostic Language Server Protocol testing bench that runs
configured language servers over stdio, performs an exhaustive
capability-gated request sweep, and writes one standalone three-column HTML
report per source file with baked CLI state for deterministic screenshots.

## Usage

Run the CLI with `python -m lsp_workbench` (or the installed `lspwb` console
script).

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```
