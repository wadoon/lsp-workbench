"""Tests for the three-column HTML report renderer and inline assets."""

from __future__ import annotations

import copy
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

from lsp_workbench.render import render_report


def _flat(sl: int, sc: int, el: int, ec: int) -> dict[str, int]:
    return {
        "start_line": sl,
        "start_character": sc,
        "end_line": el,
        "end_character": ec,
    }


def _range(sl: int, sc: int, el: int, ec: int) -> dict[str, Any]:
    return {
        "start": {"line": sl, "character": sc},
        "end": {"line": el, "character": ec},
    }


def _atom(
    index: int,
    text: str,
    start: int,
    end: int,
    line: int,
    character: int,
    end_line: int,
    end_character: int,
) -> dict[str, Any]:
    return {
        "index": index,
        "text": text,
        "start": start,
        "end": end,
        "kind": "number" if text.isdigit() else "word",
        "line": line,
        "character": character,
        "end_line": end_line,
        "end_character": end_character,
    }


def _outcome(result: Any = None, *, status: str = "ok", error: Any = None) -> dict[str, Any]:
    if status != "ok":
        return {"status": status, "result": None, "error": error}
    return {"status": "ok", "result": result, "error": None}


def _location(
    workspace_path: str | None,
    path: str | None,
    line: int,
    character: int,
    end_line: int,
    end_character: int,
    snippet: str | None,
    *,
    in_workspace: bool = True,
) -> dict[str, Any]:
    return {
        "uri": workspace_path or path or "",
        "path": path,
        "workspace_path": workspace_path,
        "line": line,
        "character": character,
        "end_line": end_line,
        "end_character": end_character,
        "snippet": snippet,
        "in_workspace": in_workspace,
        "readable": snippet is not None,
    }


def sample_report() -> dict[str, Any]:
    source = "class A {\n  int size;\n}"
    semantic_tokens = [
        {
            "line": 0,
            "character": 0,
            "length": 5,
            "type": 0,
            "modifiers": 0,
            "type_name": "keyword",
            "modifier_names": [],
        },
        {
            "line": 1,
            "character": 2,
            "length": 3,
            "type": 1,
            "modifiers": 1,
            "type_name": "type",
            "modifier_names": ["declaration"],
        },
        {
            "line": 1,
            "character": 6,
            "length": 4,
            "type": 2,
            "modifiers": 0,
            "type_name": "variable",
            "modifier_names": [],
        },
    ]
    definition_locations = {
        "kind": "locations",
        "locations": [
            _location("A.java", "A.java", 1, 6, 1, 10, "  int size;"),
            _location("sub/B.java", "sub/B.java", 0, 0, 0, 1, "class B {}"),
            _location(
                None,
                "/outside/B.java",
                0,
                0,
                0,
                1,
                None,
                in_workspace=False,
            ),
        ],
    }
    return {
        "path": "Demo.java",
        "uri": "Demo.java",
        "language_id": "java",
        "text": source,
        "atoms": [
            _atom(0, "class", 0, 5, 0, 0, 0, 5),
            _atom(1, "A", 6, 7, 0, 6, 0, 7),
            _atom(3, "int", 12, 15, 1, 2, 1, 5),
            _atom(4, "size", 16, 20, 1, 6, 1, 10),
        ],
        "capabilities": {
            "base": {
                "hoverProvider": True,
                "definitionProvider": True,
                "documentSymbolProvider": True,
                "codeLensProvider": {"resolveProvider": False},
                "inlayHintProvider": True,
                "documentLinkProvider": True,
                "documentColorProvider": True,
                "foldingRangeProvider": True,
                "semanticTokensProvider": {
                    "full": True,
                    "legend": {
                        "tokenTypes": ["keyword", "type", "variable"],
                        "tokenModifiers": ["declaration"],
                    },
                },
                "codeActionProvider": True,
                "renameProvider": {"prepareProvider": True},
                "workspace": {"workspaceFolders": {"supported": True}},
            },
            "registered": {},
            "unprobed": ["workspace"],
        },
        "initialize_result": {"capabilities": {"hoverProvider": True}},
        "server_info": {"name": "Fake LSP", "version": "1.0"},
        "server_log": [{"level": "info", "message": "server started"}],
        "errors": [],
        "diagnostics": [
            {
                "range": _range(1, 6, 1, 10),
                "severity": 1,
                "code": "bad-name",
                "source": "java",
                "codeDescription": None,
                "message": "bad <script>alert(1)</script>",
                "tags": None,
                "relatedInformation": None,
                "data": None,
            }
        ],
        "semantic_tokens": semantic_tokens,
        "document_results": {
            "textDocument/documentSymbol": _outcome(
                {
                    "kind": "document_symbols",
                    "symbols": [
                        {
                            "name": "A",
                            "detail": None,
                            "kind": 5,
                            "tags": [],
                            "deprecated": False,
                            "range": _flat(0, 0, 2, 1),
                            "selection_range": _flat(0, 6, 0, 7),
                            "children": [
                                {
                                    "name": "size",
                                    "detail": "int",
                                    "kind": 8,
                                    "tags": [],
                                    "deprecated": False,
                                    "range": _flat(1, 2, 1, 11),
                                    "selection_range": _flat(1, 6, 1, 10),
                                    "children": [],
                                }
                            ],
                        }
                    ],
                }
            ),
            "textDocument/semanticTokens/full": _outcome(
                {
                    "kind": "semantic_tokens",
                    "tokens": semantic_tokens,
                    "result_id": None,
                }
            ),
            "textDocument/codeLens": _outcome(
                {
                    "kind": "code_lenses",
                    "lenses": [
                        {
                            "range": _flat(0, 0, 0, 5),
                            "title": "Verify",
                            "command": {
                                "title": "Verify",
                                "command": "fake.verify",
                                "arguments": [],
                            },
                            "data": None,
                        }
                    ],
                }
            ),
            "textDocument/inlayHint": _outcome(
                {
                    "kind": "inlay_hints",
                    "hints": [
                        {
                            "line": 1,
                            "character": 10,
                            "label": ": int",
                            "kind": 1,
                            "tooltip": "inferred type",
                            "padding_left": None,
                            "padding_right": None,
                            "text_edits": [],
                            "data": None,
                        }
                    ],
                }
            ),
            "textDocument/documentLink": _outcome(
                {
                    "kind": "document_links",
                    "links": [
                        {
                            "range": _flat(0, 6, 0, 7),
                            "target": "A.java",
                            "path": "A.java",
                            "workspace_path": "A.java",
                            "in_workspace": True,
                            "tooltip": "A",
                            "data": None,
                        }
                    ],
                }
            ),
            "textDocument/documentColor": _outcome(
                {
                    "kind": "document_colors",
                    "colors": [
                        {
                            **_flat(1, 6, 1, 10),
                            "red": 0.5,
                            "green": 0.25,
                            "blue": 0.75,
                            "alpha": 1.0,
                        }
                    ],
                }
            ),
            "textDocument/foldingRange": _outcome(
                {
                    "kind": "folding_ranges",
                    "ranges": [
                        {
                            "start_line": 0,
                            "start_character": None,
                            "end_line": 2,
                            "end_character": None,
                            "kind": "region",
                            "collapsed_text": None,
                        }
                    ],
                }
            ),
        },
        "resolve_results": [],
        "workspace_results": [
            {
                "query": "size",
                "outcome": _outcome(
                    {
                        "kind": "workspace_symbols",
                        "symbols": [
                            {
                                "name": "size",
                                "kind": 8,
                                "container_name": "A",
                                "workspace_path": "A.java",
                                "path": "A.java",
                                "line": 1,
                                "character": 6,
                                "end_line": 1,
                                "end_character": 10,
                                "snippet": "  int size;",
                                "in_workspace": True,
                                "readable": True,
                                "location": _location(
                                    "A.java", "A.java", 1, 6, 1, 10, "  int size;"
                                ),
                                "tags": [],
                                "deprecated": False,
                                "data": None,
                            }
                        ],
                    }
                ),
            }
        ],
        "probes": [
            {
                "probe_id": "p:000000",
                "kind": "position",
                "atom_index": 0,
                "position": [0, 0],
                "range": None,
                "results": {
                    "textDocument/hover": _outcome(
                        {
                            "kind": "hover",
                            "markdown": "Hover for class docs",
                            "plaintext": None,
                            "range": None,
                        }
                    ),
                    "textDocument/declaration": _outcome(status="not_advertised"),
                },
            },
            {
                "probe_id": "p:000001",
                "kind": "position",
                "atom_index": 4,
                "position": [1, 6],
                "range": None,
                "results": {
                    "textDocument/hover": _outcome(
                        {
                            "kind": "hover",
                            "markdown": "**hover docs** for `size`",
                            "plaintext": None,
                            "range": _flat(1, 6, 1, 10),
                        }
                    ),
                    "textDocument/definition": _outcome(definition_locations),
                    "textDocument/references": _outcome(status="timeout"),
                    "textDocument/completion": _outcome(
                        status="error",
                        error={"code": -32603, "message": "boom"},
                    ),
                },
            },
            {
                "probe_id": "r:000000",
                "kind": "range",
                "atom_index": 4,
                "position": None,
                "range": [1, 6, 1, 10],
                "results": {
                    "textDocument/codeAction": _outcome(
                        {
                            "kind": "code_actions",
                            "actions": [
                                {
                                    "title": "Add name",
                                    "kind": "quickfix",
                                    "preferred": True,
                                    "diagnostics": [],
                                    "edit_preview": [
                                        {
                                            "uri": "A.java",
                                            "path": "A.java",
                                            "workspace_path": "A.java",
                                            "start_line": 1,
                                            "start_character": 6,
                                            "end_line": 1,
                                            "end_character": 10,
                                            "old_text": "old",
                                            "new_text": "name",
                                            "kind": "replace",
                                        }
                                    ],
                                    "command": None,
                                    "disabled": None,
                                    "data": None,
                                }
                            ],
                        }
                    ),
                    "textDocument/rangeFormatting": _outcome(status="not_advertised"),
                },
            },
        ],
        "summary": {
            "ok": 7,
            "error": 1,
            "timeout": 1,
            "not_advertised": 2,
        },
        "total_atoms": 4,
        "probes_issued": 4,
        "truncated": False,
    }


def _details_markup(html: str) -> str:
    marker = '<div id="details-content">'
    if marker not in html:
        raise AssertionError("details container missing")
    after = html.split(marker, 1)[1]
    return after.split('<script id="lsp-data"', 1)[0]


def sample_report_with_crlf() -> dict[str, Any]:
    report = copy.deepcopy(sample_report())
    report["text"] = "a = foo\r\nb = bar\r\n"
    report["atoms"] = [
        _atom(0, "foo", 4, 7, 0, 4, 0, 7),
        _atom(1, "bar", 13, 16, 1, 4, 1, 7),
    ]
    report["semantic_tokens"] = [
        {
            "line": 1,
            "character": 4,
            "length": 3,
            "type": 0,
            "modifiers": 0,
            "type_name": "keyword",
            "modifier_names": [],
        }
    ]
    report["diagnostics"] = []
    report["document_results"] = {}
    report["resolve_results"] = []
    report["workspace_results"] = []
    report["probes"] = [
        {
            "probe_id": "p:000000",
            "kind": "position",
            "atom_index": 1,
            "position": [1, 4],
            "range": None,
            "results": {
                "textDocument/hover": _outcome(
                    {
                        "kind": "hover",
                        "markdown": "crlf hover",
                        "plaintext": None,
                        "range": None,
                    }
                )
            },
        }
    ]
    report["total_atoms"] = 2
    report["probes_issued"] = 2
    return report


def sample_report_with_emoji() -> dict[str, Any]:
    report = copy.deepcopy(sample_report())
    report["text"] = "a = 😀foo\n"
    report["atoms"] = [_atom(0, "foo", 4, 7, 0, 6, 0, 9)]
    report["semantic_tokens"] = [
        {
            "line": 0,
            "character": 6,
            "length": 3,
            "type": 0,
            "modifiers": 0,
            "type_name": "keyword",
            "modifier_names": [],
        }
    ]
    report["diagnostics"] = [
        {
            "range": _range(0, 6, 0, 9),
            "severity": 1,
            "code": None,
            "source": "test",
            "codeDescription": None,
            "message": "bad token",
            "tags": None,
            "relatedInformation": None,
            "data": None,
        }
    ]
    report["document_results"] = {}
    report["resolve_results"] = []
    report["workspace_results"] = []
    report["probes"] = [
        {
            "probe_id": "p:000000",
            "kind": "position",
            "atom_index": 0,
            "position": [0, 6],
            "range": None,
            "results": {
                "textDocument/hover": _outcome(
                    {
                        "kind": "hover",
                        "markdown": "emoji hover",
                        "plaintext": None,
                        "range": None,
                    }
                )
            },
        }
    ]
    report["total_atoms"] = 1
    report["probes_issued"] = 1
    return report


class RenderTest(unittest.TestCase):
    def test_three_columns_static_without_js(self) -> None:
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
        self.assertIn("sm-declaration", html)
        self.assertIn("advertised / not probed", html)
        self.assertIn("advertised / probed", html)
        self.assertIn("not advertised", html)

    def test_baked_selection_and_show_all(self) -> None:
        html = render_report(
            sample_report(),
            state={
                "mode": "selection",
                "line": 1,
                "character": 6,
                "method": "textDocument/hover",
                "action": None,
            },
        )
        self.assertIn('data-state="selection"', html)
        self.assertIn("hover docs", html)
        self.assertIn("hover docs", _details_markup(html))
        state = html.split('<script id="lsp-state" type="application/json">', 1)[1].split(
            "</script>", 1
        )[0]
        self.assertIn('"mode": "selection"', state)
        all_html = render_report(sample_report(), state={"mode": "all"})
        self.assertIn('data-state="all"', all_html)
        self.assertIn("p:000001", all_html)
        all_details = _details_markup(all_html)
        self.assertIn("p:000001", all_details)
        for status in ("error", "timeout", "not_advertised"):
            self.assertIn(status, all_details)

    def test_escaping_and_json_embed(self) -> None:
        html = render_report(sample_report())
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        data = html.split('<script id="lsp-data" type="application/json">', 1)[1].split(
            "</script>", 1
        )[0]
        self.assertNotIn("</script>", data)
        self.assertIn("\\u003c", data)

    def test_locations_and_cross_report_links(self) -> None:
        html = render_report(
            sample_report(),
            rendered_reports={"A.java": "A.java.html"},
            output_relative="Demo.java.html",
        )
        self.assertIn('href="A.java.html#L2"', html)
        self.assertIn('class="loc-link"', html)
        nested = render_report(
            sample_report(),
            rendered_reports={"sub/B.java": "sub/B.java.html"},
            output_relative="dir/A.java.html",
        )
        self.assertIn('href="../sub/B.java.html#L1"', nested)
        sibling = render_report(
            sample_report(),
            rendered_reports={"sub/B.java": "sub/B.java.html"},
            output_relative="A.java.html",
        )
        self.assertIn('href="sub/B.java.html#L1"', sibling)
        html2 = render_report(sample_report(), rendered_reports={})
        self.assertNotIn('href="A.java.html#L2"', html2)
        self.assertIn("outside/B.java", html2)

    def test_action_selection_details_and_determinism(self) -> None:
        state = {
            "mode": "selection",
            "line": 1,
            "character": 6,
            "method": None,
            "action": 0,
        }
        html = render_report(sample_report(), state=state)
        self.assertIn("Add name", html)
        self.assertIn("old", html)
        self.assertIn("new", html)
        self.assertIn("data-action-index=\"0\"", html)
        details = _details_markup(html)
        self.assertIn("Add name", details)
        self.assertIn("old", details)
        self.assertIn("new", details)
        self.assertEqual(html, render_report(sample_report(), state=state))

    def test_unrelated_action_not_shown_for_other_location(self) -> None:
        html = render_report(
            sample_report(),
            state={
                "mode": "selection",
                "line": 0,
                "character": 6,
                "method": None,
                "action": 0,
            },
        )
        details = _details_markup(html)
        self.assertNotIn("Selected code action", details)
        self.assertIn("No code action 0 at this selection.", details)

    def test_selection_range_containment(self) -> None:
        html = render_report(
            sample_report(),
            state={
                "mode": "selection",
                "line": 1,
                "character": 8,
                "method": None,
                "action": None,
            },
        )
        details = _details_markup(html)
        self.assertIn("r:000000", details)
        self.assertIn("Add name", details)

    def test_assets_inline_no_external(self) -> None:
        html = render_report(sample_report())
        self.assertNotIn("<link", html)
        self.assertNotIn("<script src=", html)
        style = html.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertNotIn("http://", style)
        self.assertNotIn("https://", style)
        self.assertNotIn("@import", style)
        self.assertNotIn("@font-face", style)
        self.assertIn("grid-template-columns", style)

    def test_utf16_source_mapping_and_truncation_warning(self) -> None:
        report = sample_report_with_emoji()
        html = render_report(report)
        self.assertIn("a = 😀foo", html)
        self.assertRegex(
            html,
            r'<span class="tok st-keyword[^"]*" data-pos="0:6"[^>]*>foo</span>',
        )
        line_match = re.search(
            r'<div class="line" data-line="0">(.*?)</div>', html, re.DOTALL
        )
        self.assertIsNotNone(line_match)
        assert line_match is not None
        stripped = re.sub(r"<[^>]+>", "", line_match.group(1))
        self.assertEqual(stripped, "a = 😀foo")
        self.assertIn('<span class="diag', html)
        truncated = render_report(
            dict(
                report,
                truncated=True,
                summary={**report["summary"], "truncated": True},
            )
        )
        self.assertIn('data-truncated="true"', truncated)
        self.assertIn("truncation-warning", truncated)

    def test_crlf_source_lines_omit_cr_and_align_tokens(self) -> None:
        report = sample_report_with_crlf()
        html = render_report(report)
        self.assertNotIn("\r", html)
        line0 = re.search(r'<div class="line" data-line="0">(.*?)</div>', html, re.DOTALL)
        line1 = re.search(r'<div class="line" data-line="1">(.*?)</div>', html, re.DOTALL)
        self.assertIsNotNone(line0)
        self.assertIsNotNone(line1)
        assert line0 is not None and line1 is not None
        self.assertEqual(re.sub(r"<[^>]+>", "", line0.group(1)), "a = foo")
        self.assertEqual(re.sub(r"<[^>]+>", "", line1.group(1)), "b = bar")
        self.assertRegex(
            html,
            r'<span class="tok st-keyword" data-pos="1:4"[^>]*>bar</span>',
        )

    def test_malformed_fields_and_document_statuses(self) -> None:
        report = copy.deepcopy(sample_report())
        report["document_results"]["textDocument/codeLens"] = {
            "status": "error",
            "result": None,
            "error": {"code": -32603, "message": "lens boom"},
        }
        report["document_results"]["textDocument/inlayHint"] = {
            "status": "timeout",
            "result": None,
            "error": None,
        }
        report["document_results"]["textDocument/documentLink"] = {
            "status": "ok",
            "result": {
                "kind": "document_links",
                "links": [
                    {
                        "range": {
                            "start_line": 0,
                            "start_character": 0,
                            "end_line": 0,
                            "end_character": 1,
                        },
                        "workspace_path": ["not", "a", "string"],
                        "path": {"bad": True},
                        "target": 123,
                        "tooltip": None,
                        "in_workspace": False,
                        "data": None,
                    }
                ],
            },
            "error": None,
        }
        report["document_results"]["textDocument/documentColor"] = {
            "status": "ok",
            "result": {
                "kind": "document_colors",
                "colors": [
                    {
                        **_flat(0, 0, 0, 1),
                        "red": "1e10000",
                        "green": "nan",
                        "blue": "bad",
                        "alpha": "1e10000",
                    }
                ],
            },
            "error": None,
        }
        report["probes"][1]["results"]["textDocument/definition"]["result"][
            "locations"
        ][0].update(
            {
                "workspace_path": ["not", "a", "string"],
                "path": {"bad": True},
                "uri": 99,
            }
        )
        html = render_report(report)
        self.assertIn("status: error", html)
        self.assertIn("status: timeout", html)
        self.assertIn("lens boom", html)
        self.assertIn("(link)", html)

    def test_bundle_title_escaped(self) -> None:
        html = render_report(sample_report(), bundle_title="<Unsafe & Title>")
        self.assertIn("&lt;Unsafe &amp; Title&gt;", html)
        self.assertNotIn("<title><Unsafe", html)

    def _source_markup(self, html: str) -> str:
        start = html.index('<div class="source-lines"')
        end = html.index("</section>", start)
        return html[start:end]

    def test_selected_token_marked_and_highlights_baked(self) -> None:
        report = sample_report()
        definition = report["probes"][1]["results"]["textDocument/definition"]
        definition["result"]["locations"][0].update(
            {
                "workspace_path": "Demo.java",
                "path": "Demo.java",
                "uri": "Demo.java",
            }
        )
        report["probes"][1]["results"]["textDocument/documentHighlight"] = _outcome(
            {
                "kind": "highlights",
                "highlights": [
                    {
                        "start_line": 1,
                        "start_character": 6,
                        "end_line": 1,
                        "end_character": 10,
                        "kind": 1,
                    }
                ],
            }
        )
        state = {
            "mode": "selection",
            "line": 1,
            "character": 6,
            "method": "textDocument/hover",
            "action": None,
        }
        html = render_report(report, state=state)
        source = self._source_markup(html)
        self.assertRegex(
            source,
            r'<span class="tok st-variable is-selected" data-pos="1:6"',
        )
        self.assertIn("hl-definition", source)
        self.assertIn("hl-highlight", source)
        self.assertIn("hl-active", source)
        self.assertIn('<span class="hl hl-active hl-definition', source)
        default_source = self._source_markup(render_report(report))
        self.assertNotIn("is-selected", default_source)
        self.assertNotIn("hl-active", default_source)

        inside = render_report(
            report,
            state={
                "mode": "selection",
                "line": 1,
                "character": 8,
                "method": None,
                "action": None,
            },
        )
        self.assertRegex(
            self._source_markup(inside),
            r'<span class="tok st-variable is-selected" data-pos="1:6"',
        )

    def test_resolve_results_rendered_in_html(self) -> None:
        report = sample_report()
        report["resolve_results"] = [
            {
                "method": "codeLens/resolve",
                "index": 0,
                "outcome": _outcome(
                    {
                        "kind": "code_lens",
                        "lens": {
                            "range": _flat(0, 0, 0, 5),
                            "title": "Resolved Lens",
                            "command": {
                                "title": "Resolved Command",
                                "command": "fake.resolve",
                                "arguments": ["arg1"],
                            },
                            "data": None,
                        },
                    }
                ),
            },
            {
                "method": "inlayHint/resolve",
                "index": 0,
                "outcome": _outcome(
                    {
                        "kind": "inlay_hint",
                        "hint": {
                            "line": 1,
                            "character": 10,
                            "label": ": int",
                            "kind": 1,
                            "tooltip": "resolved hint tooltip",
                            "padding_left": None,
                            "padding_right": None,
                            "text_edits": [],
                            "data": None,
                        },
                    }
                ),
            },
            {
                "method": "inlayHint/resolve",
                "index": 1,
                "outcome": {
                    "status": "error",
                    "result": None,
                    "error": {"code": -32603, "message": "resolve exploded"},
                },
            },
            {
                "method": "documentLink/resolve",
                "index": 0,
                "outcome": _outcome(
                    {
                        "kind": "document_link",
                        "link": {
                            "range": _flat(0, 6, 0, 7),
                            "target": "A.java",
                            "path": "A.java",
                            "workspace_path": "A.java",
                            "in_workspace": True,
                            "tooltip": "link target tip",
                            "data": None,
                        },
                    }
                ),
            },
            {
                "method": "documentLink/resolve",
                "index": 1,
                "outcome": {"status": "timeout", "result": None, "error": None},
            },
            {
                "method": "codeLens/resolve",
                "index": 1,
                "outcome": {
                    "status": "not_advertised",
                    "result": None,
                    "error": None,
                },
            },
        ]
        html = render_report(
            report,
            rendered_reports={"A.java": "A.java.html"},
            output_relative="Demo.java.html",
        )
        self.assertIn('data-section="resolved"', html)
        self.assertIn("Resolved Items", html)
        self.assertIn("Resolved Lens", html)
        self.assertIn("Resolved Command", html)
        self.assertIn("fake.resolve", html)
        self.assertIn(": int", html)
        self.assertIn("resolved hint tooltip", html)
        self.assertIn("resolve exploded", html)
        self.assertIn("timeout", html)
        self.assertIn("not_advertised", html)
        self.assertIn("link target tip", html)
        self.assertIn("A.java", html)
        self.assertIn("codeLens/resolve", html)
        self.assertIn("inlayHint/resolve", html)
        self.assertIn("documentLink/resolve", html)
        self.assertIn('data-method="inlayHint/resolve"', html)
        self.assertIn('data-index="1"', html)
        self.assertEqual(html, render_report(
            report,
            rendered_reports={"A.java": "A.java.html"},
            output_relative="Demo.java.html",
        ))

    def test_selected_action_diagnostics_and_probe_link(self) -> None:
        report = sample_report()
        action = report["probes"][2]["results"]["textDocument/codeAction"]["result"][
            "actions"
        ][0]
        action["diagnostics"] = [
            {
                "range": _range(1, 6, 1, 10),
                "severity": 1,
                "code": "bad-name",
                "source": "java",
                "codeDescription": None,
                "message": "action diagnostic message",
                "tags": None,
                "relatedInformation": None,
                "data": None,
            }
        ]
        html = render_report(
            report,
            state={
                "mode": "selection",
                "line": 1,
                "character": 6,
                "method": None,
                "action": 0,
            },
        )
        details = _details_markup(html)
        self.assertIn("Selected code action", details)
        self.assertIn("action diagnostic message", details)
        self.assertIn("bad-name", details)
        self.assertIn("2:7-2:11", details)
        self.assertIn("action-diagnostics", details)
        self.assertIn("Back to probe at 1:6", details)
        self.assertRegex(details, r'<a class="probe-link"[^>]*data-pos="1:6"')
        self.assertIn("href=\"#pos=1:6&amp;method=textDocument/codeAction&amp;action=0\"", details)

    def test_diagnostic_gutter_marker_static(self) -> None:
        html = render_report(sample_report())
        source = self._source_markup(html)
        self.assertRegex(
            source,
            r'<span class="gutter-marker diag-error" data-severity="error"',
        )
        style = html.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertIn(".gutter-marker", style)
        self.assertIn(".gutter-marker.diag-error", style)
        self.assertIn(".tok.is-selected", style)
        self.assertIn(".hl-active.hl-definition", style)

    def test_inline_code_actions_deduplicated_equal_only_on_one_line(self) -> None:
        report = sample_report()
        existing_action = copy.deepcopy(
            report["probes"][2]["results"]["textDocument/codeAction"]["result"][
                "actions"
            ][0]
        )
        another_fix = {"title": "Another fix", "kind": "quickfix"}
        extract = {"title": "Extract method", "kind": "refactor.extract"}
        actions_a = {
            "kind": "code_actions",
            "actions": [existing_action, another_fix, extract],
        }
        actions_b = {
            "kind": "code_actions",
            "actions": [copy.deepcopy(existing_action), copy.deepcopy(another_fix)],
        }
        report["probes"].extend(
            [
                {
                    "probe_id": "p:000002",
                    "kind": "position",
                    "atom_index": 1,
                    "position": [1, 2],
                    "range": None,
                    "results": {"textDocument/codeAction": _outcome(actions_a)},
                },
                {
                    "probe_id": "p:000003",
                    "kind": "position",
                    "atom_index": 2,
                    "position": [1, 6],
                    "range": None,
                    "results": {"textDocument/codeAction": _outcome(actions_b)},
                },
            ]
        )
        html = render_report(report)
        self.assertEqual(html.count('class="code-actions-inline"'), 1)
        self.assertEqual(html.count('class="code-action"'), 3)
        self.assertEqual(html.count(">Add name</button>"), 1)
        self.assertIn(">Another fix</button>", html)
        self.assertIn(">Extract method</button>", html)
        self.assertNotIn("quickfix (", html)
        self.assertEqual(html, render_report(report))

    def test_app_js_selection_toggling_and_safe_markdown(self) -> None:
        html = render_report(sample_report())
        js = html.split("<script>", 1)[1].split("</script>", 1)[0]
        self.assertIn("is-selected", js)
        self.assertIn("classList.add", js)
        self.assertIn("classList.remove", js)
        self.assertIn("applySourceState", js)
        self.assertIn("function renderMarkdown", js)
        self.assertIn("renderMarkdown(result.markdown)", js)
        self.assertIn("addDiagnostics(section, found.action.diagnostics)", js)
        self.assertIn("Back to probe at", js)
        self.assertIn("createElement", js)
        self.assertIn("textContent", js)
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(unsafe, js)
        asset = Path(__file__).resolve().parents[1] / "lsp_workbench" / "assets" / "app.js"
        node = shutil.which("node")
        if node:
            proc = subprocess.run(
                [node, "--check", str(asset)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
