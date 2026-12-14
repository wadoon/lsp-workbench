import json
import tempfile, unittest
from pathlib import Path
from lsp_workbench.model import NormalizeContext, decode_semantic_tokens, normalize_result, normalize_edit
from lsp_workbench.scrub import WorkspaceScrubber

from lsprotocol import types
from lsprotocol.converters import get_converter

from lsp_workbench.model import resolve_location, normalize_diagnostics, normalize_edits
from lsp_workbench.plan import METHODS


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

    # -- additional focused coverage -------------------------------------

    def test_every_method_is_safe_deterministic_and_json_serializable(self):
        for spec in METHODS:
            for empty in (None, [], {}):
                with self.subTest(method=spec.method, empty=empty):
                    first = normalize_result(spec.method, empty, self.ctx)
                    second = normalize_result(spec.method, empty, self.ctx)
                    self.assertIsInstance(first, dict)
                    self.assertIn("kind", first)
                    self.assertEqual(first, second)
                    json.dumps(first, sort_keys=True)

    def test_hover_variants_and_scrubbing(self):
        ctx = self.ctx
        plain = normalize_result("textDocument/hover", {"contents": {"kind": "plaintext", "value": "text"}}, ctx)
        self.assertEqual((plain["kind"], plain["plaintext"], plain["markdown"]), ("hover", "text", None))
        raw = normalize_result("textDocument/hover", {"contents": "**x**"}, ctx)
        self.assertEqual(raw["markdown"], "**x**")
        listing = normalize_result("textDocument/hover", {"contents": [
            "one", {"language": "java", "value": "int x;"}, {"kind": "markdown", "value": f"see {self.root}/A.java"}]}, ctx)
        self.assertIn("```java\nint x;\n```", listing["markdown"])
        self.assertIn("see A.java", listing["markdown"])
        self.assertNotIn(str(self.root), listing["markdown"])
        self.assertIsNone(normalize_result("textDocument/hover", None, ctx)["range"])

    def test_resolve_location_edges(self):
        rg = self.loc(0)["range"]
        missing = resolve_location((self.root / "missing.java").as_uri(), rg, self.ctx)
        self.assertTrue(missing["in_workspace"])
        self.assertEqual(missing["workspace_path"], "missing.java")
        self.assertFalse(missing["readable"])
        self.assertIsNone(missing["snippet"])

        non_file = resolve_location("untitled:Untitled-1", rg, self.ctx)
        self.assertEqual(non_file["uri"], "untitled:Untitled-1")
        self.assertIsNone(non_file["path"])
        self.assertIsNone(non_file["workspace_path"])
        self.assertFalse(non_file["in_workspace"])
        self.assertFalse(non_file["readable"])
        self.assertIsNone(non_file["snippet"])

        win = resolve_location("file:///C:/ws/A.java", rg, self.ctx)
        self.assertEqual(win["path"], "C:/ws/A.java")
        self.assertFalse(win["in_workspace"])

    def test_resolve_location_percent_encoding_and_read_text_callback(self):
        spaced_root = Path(self.tmp.name) / "my ws"
        spaced_root.mkdir()
        spaced_file = spaced_root / "sp ace.java"
        spaced_file.write_text("alpha\nbeta\n")
        ctx = NormalizeContext(root=spaced_root, scrubber=WorkspaceScrubber(spaced_root))
        loc = resolve_location(spaced_file.as_uri(), {
            "start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 4}}, ctx)
        self.assertEqual(loc["workspace_path"], "sp ace.java")
        self.assertEqual(loc["path"], str(spaced_file))
        self.assertEqual(loc["snippet"], "alpha\nbeta")
        self.assertEqual(loc["uri"], "sp%20ace.java")

        calls = []

        def read_text(path):
            calls.append(path)
            return "from callback\n"

        ctx2 = NormalizeContext(
            root=self.root, scrubber=WorkspaceScrubber(self.root), read_text=read_text
        )
        loc = resolve_location((self.root / "A.java").as_uri(), self.loc(1)["range"], ctx2)
        self.assertEqual(loc["snippet"], "from callback")
        self.assertEqual(calls, [self.root / "A.java"])
        missing = Path(self.tmp.name) / "B.java"
        resolve_location(missing.as_uri(), self.loc(0)["range"], ctx2)
        self.assertEqual(calls, [self.root / "A.java"])  # external not read
        ctx3 = NormalizeContext(
            root=self.root,
            scrubber=WorkspaceScrubber(self.root),
            allow_external_snippets=True,
            read_text=read_text,
        )
        loc = resolve_location(missing.as_uri(), self.loc(0)["range"], ctx3)
        self.assertEqual(loc["snippet"], "from callback")
        self.assertTrue(loc["readable"])
        self.assertEqual(calls[-1], missing)

    def test_normalize_edit_kinds_utf16_crlf_and_resource_ops(self):
        ug = self.root / "E.java"
        ug.write_text("a😀foo\r\nbar\n")
        uri = ug.as_uri()

        def preview(start, end, **extra):
            edit = {
                "changes": {
                    uri: [
                        {
                            "range": {
                                "start": {"line": start[0], "character": start[1]},
                                "end": {"line": end[0], "character": end[1]},
                            },
                            **extra,
                        }
                    ]
                }
            }
            return normalize_edit(edit, self.ctx)[0]

        e = preview((0, 1), (0, 6), newText="Z")
        self.assertEqual((e["old_text"], e["new_text"], e["kind"]), ("😀foo", "Z", "replace"))
        self.assertEqual((e["start_line"], e["start_character"], e["end_line"], e["end_character"]), (0, 1, 0, 6))

        multi = preview((0, 0), (1, 3), newText="M")
        self.assertEqual(multi["old_text"], "a😀foo\nbar")
        raw_ctx = NormalizeContext(
            root=self.root,
            scrubber=WorkspaceScrubber(self.root),
            read_text=lambda path: path.read_bytes().decode("utf-8"),
        )
        raw_multi = normalize_edit(
            {"changes": {uri: [{
                "range": {"start": {"line": 0, "character": 0},
                          "end": {"line": 1, "character": 3}},
                "newText": "M"}]}},
            raw_ctx,
        )[0]
        self.assertEqual(raw_multi["old_text"], "a😀foo\r\nbar")

        ins = preview((1, 0), (1, 0), newText="new")
        self.assertEqual((ins["old_text"], ins["new_text"], ins["kind"]), ("", "new", "insert"))

        dele = preview((1, 0), (1, 3), newText="")
        self.assertEqual((dele["old_text"], dele["new_text"], dele["kind"]), ("bar", "", "delete"))

        snippet = preview((0, 0), (0, 2), snippet={"kind": "snippet", "value": "snip"})
        self.assertEqual((snippet["new_text"], snippet["kind"]), ("snip", "snippet"))

        annotated = preview((0, 0), (0, 1), newText="A", annotationId="id")
        self.assertEqual(annotated["new_text"], "A")

        single = normalize_edit(
            {"uri": uri, "range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 3}},
             "newText": "X"},
            self.ctx,
        )
        self.assertEqual(single[0]["old_text"], "bar")

        outside_edit = normalize_edit(
            {"changes": {self.outside.as_uri(): [
                {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 7}},
                 "newText": "Y"}]}},
            self.ctx,
        )
        self.assertEqual(outside_edit[0]["old_text"], None)
        self.assertEqual(outside_edit[0]["workspace_path"], None)
        self.assertEqual(outside_edit[0]["new_text"], "Y")

        resource_only = normalize_edit(
            {"documentChanges": [
                {"kind": "create", "uri": (self.root / "new.java").as_uri()},
                {"kind": "rename", "oldUri": uri, "newUri": (self.root / "F.java").as_uri()},
                {"kind": "delete", "uri": uri},
            ]},
            self.ctx,
        )
        self.assertEqual(resource_only, [])
        self.assertEqual(normalize_edit(None, self.ctx), [])
        self.assertEqual(normalize_edit({}, self.ctx), [])
        self.assertEqual(normalize_edit([], self.ctx), [])
        # No edits are applied to disk.
        self.assertEqual(ug.read_bytes().decode("utf-8"), "a😀foo\r\nbar\n")

    def test_diagnostics_sort_scrub_structure_and_report_shapes(self):
        items = [
            {"range": {"start": {"line": 2, "character": 0}, "end": {"line": 2, "character": 1}},
             "message": f"later at {self.root}/A.java", "severity": None, "source": f"src {self.root}/A.java",
             "code": f"{self.root}/E1", "data": {"where": f"{self.root}/A.java"},
             "relatedInformation": [{
                 "location": {"uri": (self.root / "A.java").as_uri(),
                              "range": {"start": {"line": 0, "character": 0},
                                        "end": {"line": 0, "character": 1}}},
                 "message": f"rel {self.root}/A.java",
             }]},
            {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}},
             "message": "first", "severity": 1, "source": "s", "code": 7},
        ]
        diags = normalize_diagnostics(items, self.ctx)
        self.assertEqual([d["message"] for d in diags], ["first", f"later at A.java"])
        self.assertEqual(diags[1]["source"], "src A.java")
        self.assertEqual(diags[1]["code"], "E1")
        self.assertEqual(diags[1]["data"], {"where": "A.java"})
        self.assertEqual(diags[1]["relatedInformation"][0]["message"], "rel A.java")
        converter = get_converter()
        for diag in diags:
            structured = converter.structure(diag, types.Diagnostic)
            self.assertIsInstance(structured, types.Diagnostic)
        self.assertEqual(converter.structure(diags[0], types.Diagnostic).code, 7)

        res = normalize_result("textDocument/diagnostic", {"items": items}, self.ctx)
        self.assertEqual(res["kind"], "diagnostics")
        self.assertEqual([d["message"] for d in res["diagnostics"]], ["first", f"later at A.java"])
        bare = normalize_result("textDocument/diagnostic", items, self.ctx)
        self.assertEqual(len(bare["diagnostics"]), 2)
        unchanged = normalize_result(
            "textDocument/diagnostic",
            {"kind": "unchanged", "resultId": f"id {self.root}/A.java"},
            self.ctx,
        )
        self.assertEqual(unchanged["diagnostics"], [])
        self.assertEqual(unchanged["result_id"], "id A.java")

    def test_semantic_token_decoding_edges(self):
        toks = decode_semantic_tokens([0, 0, 1, 0, 0], None)
        self.assertEqual(len(toks), 1)
        self.assertEqual((toks[0]["type_name"], toks[0]["modifier_names"]), ("0", []))
        legend = {"tokenTypes": ["t"], "tokenModifiers": ["a", "b", "c"]}
        toks = decode_semantic_tokens([2, 3, 1, 0, 0b101, 0, 4, 2, 5, 0], legend)
        self.assertEqual((toks[0]["line"], toks[0]["character"]), (2, 3))
        self.assertEqual((toks[0]["type_name"], toks[0]["modifier_names"]), ("t", ["a", "c"]))
        self.assertEqual((toks[1]["line"], toks[1]["character"]), (2, 7))
        self.assertEqual((toks[1]["type_name"], toks[1]["modifier_names"]), ("5", []))
        self.assertEqual(len(decode_semantic_tokens([0, 0, 1, 0, 0, 9], legend)), 1)
        self.assertEqual(decode_semantic_tokens(None, legend), [])
        full = normalize_result(
            "textDocument/semanticTokens/full",
            {"data": [0, 0, 3, 0, 1], "resultId": "r1"},
            self.ctx,
            legend={"tokenTypes": ["keyword"], "tokenModifiers": ["declaration"]},
        )
        self.assertEqual(full["kind"], "semantic_tokens")
        self.assertEqual(full["tokens"][0]["type_name"], "keyword")

    def test_code_actions_commands_preferred_disabled_and_changes_map(self):
        actions = [
            {"title": f"Go {self.root}/A.java", "command": "cmd.run",
             "arguments": [f"{self.root}/A.java", 3]},
            {"title": "Fix", "kind": "quickfix", "isPreferred": True,
             "disabled": {"reason": f"cannot {self.root}/A.java"},
             "diagnostics": [{"range": {"start": {"line": 0, "character": 0},
                                         "end": {"line": 0, "character": 1}},
                              "message": f"at {self.root}/A.java"}],
             "edit": {"changes": {(self.root / "A.java").as_uri(): [
                 {"range": {"start": {"line": 0, "character": 0},
                            "end": {"line": 0, "character": 5}}, "newText": "fixed"}]}},
             "data": {"path": f"{self.root}/A.java"}},
        ]
        res = normalize_result("textDocument/codeAction", actions, self.ctx)
        self.assertEqual(res["kind"], "code_actions")
        command_action, fix = res["actions"]
        self.assertEqual(command_action["title"], "Go A.java")
        self.assertEqual(command_action["edit_preview"], [])
        self.assertEqual(command_action["command"]["arguments"], ["A.java", 3])
        self.assertTrue(fix["preferred"])
        self.assertEqual(fix["disabled"], {"reason": "cannot A.java"})
        self.assertEqual(fix["diagnostics"][0]["message"], "at A.java")
        self.assertEqual(fix["data"], {"path": "A.java"})
        preview = fix["edit_preview"][0]
        self.assertEqual((preview["old_text"], preview["new_text"], preview["kind"]), ("line0", "fixed", "replace"))

    def test_code_lens_inlay_link_resolve_shapes_and_scrubbing(self):
        rg = self.loc(0)["range"]
        lens = normalize_result("textDocument/codeLens", [{
            "range": rg,
            "command": {"title": f"See {self.root}/A.java", "command": "ver", "arguments": []},
            "data": {"file": f"{self.root}/A.java"},
        }], self.ctx)["lenses"][0]
        self.assertEqual(lens["title"], "See A.java")
        self.assertEqual(lens["data"], {"file": "A.java"})
        self.assertEqual(lens["range"]["start_line"], 0)

        lens_resolved = normalize_result("codeLens/resolve", {
            "range": rg, "command": {"title": "Resolved", "command": "ver"}
        }, self.ctx)
        self.assertEqual(lens_resolved["kind"], "code_lens")
        self.assertEqual(lens_resolved["lens"]["title"], "Resolved")

        hints = normalize_result("textDocument/inlayHint", [{
            "position": {"line": 1, "character": 2},
            "label": [{"value": "a"}, {"value": f"b {self.root}/A.java"}],
            "kind": 2,
            "tooltip": {"kind": "markdown", "value": f"tip {self.root}/A.java"},
            "paddingLeft": True,
            "paddingRight": False,
            "textEdits": [{"range": rg, "newText": "h"}],
            "data": f"{self.root}/A.java",
        }], self.ctx)["hints"][0]
        self.assertEqual(hints["label"], "ab A.java")
        self.assertEqual((hints["line"], hints["character"]), (1, 2))
        self.assertEqual(hints["tooltip"], "tip A.java")
        self.assertEqual((hints["padding_left"], hints["padding_right"]), (True, False))
        self.assertEqual(hints["text_edits"][0]["new_text"], "h")
        self.assertEqual(hints["data"], "A.java")
        hint_resolved = normalize_result("inlayHint/resolve", {
            "position": {"line": 0, "character": 0}, "label": "x"
        }, self.ctx)
        self.assertEqual(hint_resolved["kind"], "inlay_hint")
        self.assertEqual(hint_resolved["hint"]["label"], "x")

        links = normalize_result("textDocument/documentLink", [
            {"range": rg, "target": self.outside.as_uri(), "tooltip": f"open {self.root}/A.java",
             "data": {"p": f"{self.root}/A.java"}},
            {"range": rg, "target": "https://example.org"},
            {"range": rg},
        ], self.ctx)["links"]
        self.assertEqual(links[0]["workspace_path"], None)
        self.assertEqual(links[0]["path"], str(self.outside))
        self.assertFalse(links[0]["in_workspace"])
        self.assertEqual(links[0]["tooltip"], "open A.java")
        self.assertEqual(links[0]["data"], {"p": "A.java"})
        self.assertEqual(links[1]["target"], "https://example.org")
        self.assertIsNone(links[1]["path"])
        self.assertIsNone(links[2]["target"])
        link_resolved = normalize_result("documentLink/resolve", {
            "range": rg, "target": (self.root / "A.java").as_uri()
        }, self.ctx)
        self.assertEqual(link_resolved["kind"], "document_link")
        self.assertEqual(link_resolved["link"]["workspace_path"], "A.java")

    def test_folding_selection_highlight_references_and_links(self):
        rg = self.loc(0)["range"]
        folds = normalize_result("textDocument/foldingRange", [
            {"startLine": 0, "endLine": 2, "kind": "region", "collapsedText": f"x {self.root}/A.java"}
        ], self.ctx)["ranges"]
        self.assertEqual((folds[0]["start_line"], folds[0]["end_line"]), (0, 2))
        self.assertIsNone(folds[0]["start_character"])
        self.assertEqual(folds[0]["collapsed_text"], "x A.java")

        sels = normalize_result("textDocument/selectionRange", [{
            "range": self.loc(0)["range"],
            "parent": {"range": self.loc(1)["range"],
                       "parent": {"range": self.loc(2)["range"]}},
        }], self.ctx)["ranges"]
        self.assertEqual(sels[0]["start_line"], 0)
        self.assertEqual(sels[0]["parent"]["start_line"], 1)
        self.assertEqual(sels[0]["parent"]["parent"]["end_line"], 2)
        self.assertIsNone(sels[0]["parent"]["parent"]["parent"])

        highlights = normalize_result("textDocument/documentHighlight", [
            {"range": self.loc(2)["range"], "kind": 2},
            {"range": self.loc(1)["range"]},
        ], self.ctx)
        self.assertEqual(highlights["kind"], "highlights")
        self.assertEqual([h["start_line"] for h in highlights["highlights"]], [2, 1])
        self.assertEqual(highlights["highlights"][0]["kind"], 2)

        refs = normalize_result("textDocument/references", [self.loc(2), self.loc(1)], self.ctx)
        self.assertEqual(refs["kind"], "locations")
        self.assertEqual([l["line"] for l in refs["locations"]], [2, 1])

        link = normalize_result("textDocument/definition", [{
            "originSelectionRange": self.loc(0)["range"],
            "targetUri": (self.root / "A.java").as_uri(),
            "targetRange": self.loc(2)["range"],
            "targetSelectionRange": self.loc(1)["range"],
        }], self.ctx)["locations"][0]
        self.assertEqual((link["line"], link["character"]), (1, 0))
        self.assertEqual(link["workspace_path"], "A.java")

    def test_prepare_rename_linked_editing_symbols_completion_signature(self):
        prep = normalize_result("textDocument/prepareRename", None, self.ctx)
        self.assertFalse(prep["available"])
        prep = normalize_result("textDocument/prepareRename", self.loc(1)["range"], self.ctx)
        self.assertTrue(prep["available"])
        self.assertEqual(prep["range"]["start_line"], 1)
        prep = normalize_result(
            "textDocument/prepareRename",
            {"range": self.loc(0)["range"], "placeholder": f"name {self.root}/A.java"},
            self.ctx,
        )
        self.assertEqual(prep["placeholder"], "name A.java")
        prep = normalize_result("textDocument/prepareRename", {"defaultBehavior": True}, self.ctx)
        self.assertTrue(prep["default_behavior"])

        linked = normalize_result(
            "textDocument/linkedEditingRange",
            {"ranges": [self.loc(0)["range"]], "wordPattern": f"{self.root}/A.java"},
            self.ctx,
        )
        self.assertEqual(linked["word_pattern"], "A.java")
        self.assertEqual(linked["ranges"][0]["start_line"], 0)

        syms = normalize_result("textDocument/documentSymbol", [{
            "name": "A", "detail": f"in {self.root}/A.java", "kind": 5,
            "range": self.loc(0)["range"], "selectionRange": self.loc(0)["range"],
            "tags": [1],
            "children": [{"name": "m", "kind": 6, "range": self.loc(1)["range"],
                          "selectionRange": self.loc(1)["range"]}],
        }], self.ctx)["symbols"]
        self.assertEqual(syms[0]["detail"], "in A.java")
        self.assertEqual(syms[0]["children"][0]["name"], "m")
        self.assertEqual(syms[0]["tags"], [1])

        ws = normalize_result("workspace/symbol", [
            {"name": f"A {self.root}/A.java", "kind": 5,
             "location": {"uri": self.outside.as_uri(), "range": self.loc(0)["range"]}},
        ], self.ctx)["symbols"][0]
        self.assertEqual(ws["name"], "A A.java")
        self.assertIsNone(ws["workspace_path"])
        self.assertFalse(ws["in_workspace"])

        comp = normalize_result("textDocument/completion", [
            {"label": "bar", "documentation": {"kind": "markdown", "value": f"doc {self.root}/A.java"},
             "command": {"title": "t", "command": "c", "arguments": [f"{self.root}/A.java"]},
             "data": {"path": f"{self.root}/A.java"}}
        ], self.ctx)
        self.assertFalse(comp["is_incomplete"])
        self.assertEqual(comp["items"][0]["documentation"], "doc A.java")
        self.assertEqual(comp["items"][0]["command"]["arguments"], ["A.java"])
        self.assertEqual(comp["items"][0]["data"], {"path": "A.java"})

        sig = normalize_result("textDocument/signatureHelp", {
            "signatures": [
                {"label": f"f({self.root}/A.java)",
                 "documentation": f"doc {self.root}/A.java",
                 "parameters": [{"label": [0, 3], "documentation": "param"}]}
            ],
            "activeSignature": 0,
            "activeParameter": 0,
        }, self.ctx)
        self.assertEqual(sig["signatures"][0]["label"], "f(A.java)")
        self.assertEqual(sig["signatures"][0]["documentation"], "doc A.java")
        self.assertEqual(sig["signatures"][0]["parameters"][0]["label"], [0, 3])

    def test_rename_and_range_formatting_edit_results(self):
        ws = {"changes": {(self.root / "A.java").as_uri(): [
            {"range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 5}},
             "newText": "renamed"}]}}
        res = normalize_result("textDocument/rename", ws, self.ctx)
        self.assertEqual(res["kind"], "edits")
        self.assertEqual((res["edits"][0]["old_text"], res["edits"][0]["new_text"]), ("line1", "renamed"))
        rf = normalize_result("textDocument/rangeFormatting", [
            {"range": self.loc(2)["range"], "newText": "fmt"}
        ], self.ctx)
        self.assertEqual(rf["edits"][0]["new_text"], "fmt")
        self.assertEqual(normalize_edits("textDocument/rename", None, self.ctx), {"kind": "edits", "edits": []})

    def test_formatting_and_range_formatting_use_document_uri(self):
        uri = (self.root / "A.java").as_uri()
        fmt = normalize_result("textDocument/formatting", [
            {"range": self.loc(0)["range"], "newText": "X"}
        ], self.ctx, document_uri=uri)
        edit = fmt["edits"][0]
        self.assertEqual(edit["new_text"], "X")
        self.assertEqual(edit["workspace_path"], "A.java")
        self.assertEqual(edit["old_text"], "line0")
        self.assertEqual(edit["path"], str(self.root / "A.java"))
        self.assertEqual(edit["kind"], "replace")

        rf = normalize_result("textDocument/rangeFormatting", [
            {"range": self.loc(2)["range"], "newText": "Y"}
        ], self.ctx, document_uri=uri)
        edit = rf["edits"][0]
        self.assertEqual(edit["new_text"], "Y")
        self.assertEqual(edit["workspace_path"], "A.java")
        self.assertEqual(edit["old_text"], "line2")

        # Without document_uri, bare TextEdits keep the previous behavior.
        bare = normalize_result("textDocument/formatting", [
            {"range": self.loc(0)["range"], "newText": "X"}
        ], self.ctx)
        self.assertIsNone(bare["edits"][0]["workspace_path"])
        self.assertIsNone(bare["edits"][0]["old_text"])

        # Explicit edit URIs still win over the fallback document_uri.
        sf = self.root / "Other.java"
        sf.write_text("other\n")
        single = normalize_edit(
            {"range": {"start": {"line": 0, "character": 0},
                       "end": {"line": 0, "character": 5}}, "newText": "Z"},
            self.ctx,
            default_uri=sf.as_uri(),
        )
        self.assertEqual(single[0]["workspace_path"], "Other.java")
        self.assertEqual(single[0]["old_text"], "other")


if __name__ == "__main__":
    unittest.main()
