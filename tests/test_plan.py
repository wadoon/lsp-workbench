import unittest
from lsprotocol import types
from lsp_workbench.plan import (METHODS, CapabilitySnapshot, build_plan,
    document_params, position_params, range_params, resolve_params)
from lsp_workbench.text import LineIndex

def spec(method):
    return next(m for m in METHODS if m.method == method)

class PlanTest(unittest.TestCase):
    def test_registry_has_28_methods(self):
        self.assertEqual(len(METHODS), 28)
        self.assertEqual(len({m.method for m in METHODS}), 28)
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
        self.assertEqual([p.range for p in plan.ranges], [(0, 0, 0, 1), (0, 2, 0, 3)])  # diagnostic duplicate deduped
        self.assertEqual([p.probe_id for p in plan.ranges], ["r:000000", "r:000001"])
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

    def test_extra_resolve_param_types_and_document_params(self):
        hint = resolve_params(spec("inlayHint/resolve"),
                              {"position": {"line": 0, "character": 1}, "label": "int"})
        self.assertIsInstance(hint, types.InlayHint)
        self.assertEqual(hint.label, "int")
        link = resolve_params(spec("documentLink/resolve"),
                              {"range": {"start": {"line": 0, "character": 0},
                                         "end": {"line": 0, "character": 1}},
                               "target": "file:///a"})
        self.assertIsInstance(link, types.DocumentLink)
        self.assertEqual(link.target, "file:///a")
        self.assertIsInstance(
            document_params(spec("textDocument/documentSymbol"), "file:///a", whole_range=(0, 0, 0, 0)),
            types.DocumentSymbolParams)
        self.assertIsInstance(
            document_params(spec("textDocument/formatting"), "file:///a", whole_range=(0, 0, 0, 0)),
            types.DocumentFormattingParams)

    def test_code_action_closed_interval_overlap_boundaries(self):
        snap = CapabilitySnapshot(base={"codeActionProvider": True})
        plan = build_plan("abc", snap)
        self.assertEqual(plan.ranges[0].range, (0, 0, 0, 3))
        touching = [{"range": {"start": {"line": 0, "character": 3},
                               "end": {"line": 0, "character": 4}}, "message": "touching"}]
        p = range_params(spec("textDocument/codeAction"), "file:///a", (0, 0, 0, 3), touching)
        self.assertEqual(len(p.context.diagnostics), 1)
        disjoint = [{"range": {"start": {"line": 0, "character": 4},
                               "end": {"line": 0, "character": 5}}, "message": "disjoint"}]
        p = range_params(spec("textDocument/codeAction"), "file:///a", (0, 0, 0, 3), disjoint)
        self.assertEqual(p.context.diagnostics, [])

    def test_plan_collections_and_diagnostic_probe_ids(self):
        snap = CapabilitySnapshot(base={"hoverProvider": True, "codeActionProvider": True,
                                        "selectionRangeProvider": True, "workspaceSymbolProvider": True})
        plan = build_plan("a b", snap, diagnostic_ranges=[(1, 0, 1, 1)])
        self.assertEqual([p.probe_id for p in plan.positions], ["p:000000", "p:000001"])
        self.assertEqual([p.probe_id for p in plan.ranges], ["r:000000", "r:000001", "r:000002"])
        self.assertEqual(plan.workspace_queries, ("a", "b"))
        self.assertIsNotNone(plan.selection_method)
        self.assertEqual(plan.selection_method.method, "textDocument/selectionRange")

if __name__ == "__main__":
    unittest.main()
