"""LSP method registry, capability snapshot, probe plan, and params builders."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from lsprotocol import types
from lsprotocol.converters import get_converter

from lsp_workbench.tokens import Atom, scan_atoms

_CONVERTER = get_converter()


@dataclass(frozen=True)
class MethodSpec:
    """A single LSP request method and how it is gated, planned, and labelled."""

    method: str
    probe_kind: str
    capability: str
    label: str


METHODS: tuple[MethodSpec, ...] = (
    # position probes
    MethodSpec("textDocument/hover", "position", "hoverProvider", "Hover"),
    MethodSpec("textDocument/definition", "position", "definitionProvider", "Definition"),
    MethodSpec("textDocument/declaration", "position", "declarationProvider", "Declaration"),
    MethodSpec("textDocument/typeDefinition", "position", "typeDefinitionProvider", "Type Definition"),
    MethodSpec("textDocument/implementation", "position", "implementationProvider", "Implementation"),
    MethodSpec("textDocument/references", "position", "referencesProvider", "References"),
    MethodSpec("textDocument/documentHighlight", "position", "documentHighlightProvider", "Document Highlight"),
    MethodSpec("textDocument/completion", "position", "completionProvider", "Completion"),
    MethodSpec("textDocument/signatureHelp", "position", "signatureHelpProvider", "Signature Help"),
    MethodSpec("textDocument/prepareRename", "position", "renameProvider.prepareProvider", "Prepare Rename"),
    MethodSpec("textDocument/rename", "position", "renameProvider", "Rename"),
    MethodSpec("textDocument/linkedEditingRange", "position", "linkedEditingRangeProvider", "Linked Editing Range"),
    # range probes
    MethodSpec("textDocument/codeAction", "range", "codeActionProvider", "Code Actions"),
    MethodSpec("textDocument/rangeFormatting", "range", "documentRangeFormattingProvider", "Range Formatting"),
    # document probes
    MethodSpec("textDocument/documentSymbol", "document", "documentSymbolProvider", "Document Symbols"),
    MethodSpec("textDocument/diagnostic", "document", "diagnosticProvider", "Diagnostics"),
    MethodSpec("textDocument/semanticTokens/full", "document", "semanticTokensProvider", "Semantic Tokens"),
    MethodSpec("textDocument/foldingRange", "document", "foldingRangeProvider", "Folding Ranges"),
    MethodSpec("textDocument/codeLens", "document", "codeLensProvider", "Code Lenses"),
    MethodSpec("textDocument/documentLink", "document", "documentLinkProvider", "Document Links"),
    MethodSpec("textDocument/inlayHint", "document", "inlayHintProvider", "Inlay Hints"),
    MethodSpec("textDocument/formatting", "document", "documentFormattingProvider", "Formatting"),
    MethodSpec("textDocument/documentColor", "document", "documentColorProvider", "Document Colors"),
    # selection probe
    MethodSpec("textDocument/selectionRange", "selection", "selectionRangeProvider", "Selection Range"),
    # resolve probes
    MethodSpec("codeLens/resolve", "resolve", "codeLensProvider.resolveProvider", "Resolve Code Lens"),
    MethodSpec("inlayHint/resolve", "resolve", "inlayHintProvider.resolveProvider", "Resolve Inlay Hint"),
    MethodSpec("documentLink/resolve", "resolve", "documentLinkProvider.resolveProvider", "Resolve Document Link"),
    MethodSpec("completionItem/resolve", "resolve", "completionProvider.resolveProvider", "Resolve Completion Item"),
    # workspace probe
    MethodSpec("workspace/symbol", "workspace", "workspaceSymbolProvider", "Workspace Symbols"),
)

_METHOD_BY_NAME = {m.method: m for m in METHODS}
_CAPABILITY_ROOTS = {m.capability.split(".", 1)[0] for m in METHODS}


def _capability_supported(base: dict[str, Any], capability: str) -> bool:
    value: Any = base
    for part in capability.split("."):
        if not isinstance(value, dict) or part not in value:
            return False
        value = value[part]
    if isinstance(value, dict):
        return True
    return bool(value)


@dataclass(frozen=True)
class CapabilitySnapshot:
    """Frozen initialize-time capabilities plus a dynamic-registration overlay."""

    base: dict[str, Any]
    registered: dict[str, Any] = field(default_factory=dict)

    def supports_spec(self, spec: MethodSpec) -> bool:
        if spec.method in self.registered:
            return bool(self.registered[spec.method])
        return _capability_supported(self.base, spec.capability)

    def supports_method(self, method: str) -> bool:
        if method in self.registered:
            return bool(self.registered[method])
        spec = _METHOD_BY_NAME.get(method)
        if spec is None:
            return False
        return _capability_supported(self.base, spec.capability)

    def unprobed_capabilities(self) -> list[str]:
        return sorted(key for key in self.base if key not in _CAPABILITY_ROOTS)


@dataclass(frozen=True)
class Probe:
    """One probe target: either a UTF-16 position or a four-integer range."""

    probe_id: str
    kind: str
    atom: Atom | None
    position: tuple[int, int] | None
    range: tuple[int, int, int, int] | None


@dataclass(frozen=True)
class ProbePlan:
    """Deterministic per-document probe targets and capability-gated methods."""

    atoms: tuple[Atom, ...]
    positions: tuple[Probe, ...]
    ranges: tuple[Probe, ...]
    document_methods: tuple[MethodSpec, ...]
    position_methods: tuple[MethodSpec, ...]
    range_methods: tuple[MethodSpec, ...]
    resolve_methods: tuple[MethodSpec, ...]
    selection_method: MethodSpec | None
    workspace_query_method: MethodSpec | None
    workspace_queries: tuple[str, ...]
    total_atoms: int
    truncated: bool


def build_plan(
    text: str,
    snapshot: CapabilitySnapshot,
    *,
    max_probes: int = 2000,
    diagnostic_ranges: Sequence[tuple[int, int, int, int]] = (),
    semantic_token_starts: Sequence[tuple[int, int]] = (),
) -> ProbePlan:
    """Build the deterministic probe plan for one document."""
    all_atoms = scan_atoms(text)
    total_atoms = len(all_atoms)
    if max_probes > 0:
        retained = tuple(all_atoms[:max_probes])
        truncated = total_atoms > max_probes
    else:
        retained = tuple(all_atoms)
        truncated = False

    atom_by_position: dict[tuple[int, int], Atom] = {
        (atom.line, atom.character): atom for atom in retained
    }
    position_keys = set(atom_by_position)
    position_keys.update((line, character) for line, character in semantic_token_starts)
    positions = tuple(
        Probe(
            probe_id=f"p:{index:06d}",
            kind="position",
            atom=atom_by_position.get(key),
            position=key,
            range=None,
        )
        for index, key in enumerate(sorted(position_keys))
    )

    # Range probes are deduplicated by atom text (first occurrence wins), so
    # repeated identifiers share one range probe; diagnostic ranges are merged
    # and exact-duplicate ranges collapse.
    atom_by_range: dict[tuple[int, int, int, int], Atom] = {}
    seen_atom_texts: set[str] = set()
    for atom in retained:
        if atom.text in seen_atom_texts:
            continue
        seen_atom_texts.add(atom.text)
        atom_by_range.setdefault(
            (atom.line, atom.character, atom.end_line, atom.end_character), atom
        )
    range_keys = set(atom_by_range)
    range_keys.update(tuple(range_) for range_ in diagnostic_ranges)
    ranges = tuple(
        Probe(
            probe_id=f"r:{index:06d}",
            kind="range",
            atom=atom_by_range.get(key),
            position=None,
            range=key,
        )
        for index, key in enumerate(sorted(range_keys))
    )

    supported = [m for m in METHODS if snapshot.supports_spec(m)]
    document_methods = tuple(m for m in supported if m.probe_kind == "document")
    position_methods = tuple(m for m in supported if m.probe_kind == "position")
    range_methods = tuple(m for m in supported if m.probe_kind == "range")
    resolve_methods = tuple(m for m in supported if m.probe_kind == "resolve")
    selection_method = next((m for m in supported if m.probe_kind == "selection"), None)
    workspace_query_method = next((m for m in supported if m.probe_kind == "workspace"), None)
    workspace_queries = (
        tuple(sorted({atom.text for atom in retained}))
        if workspace_query_method is not None
        else ()
    )

    return ProbePlan(
        atoms=retained,
        positions=positions,
        ranges=ranges,
        document_methods=document_methods,
        position_methods=position_methods,
        range_methods=range_methods,
        resolve_methods=resolve_methods,
        selection_method=selection_method,
        workspace_query_method=workspace_query_method,
        workspace_queries=workspace_queries,
        total_atoms=total_atoms,
        truncated=truncated,
    )


def _text_document(uri: str) -> types.TextDocumentIdentifier:
    return types.TextDocumentIdentifier(uri=uri)


def _position(position: tuple[int, int]) -> types.Position:
    return types.Position(line=position[0], character=position[1])


def _range(range_: tuple[int, int, int, int]) -> types.Range:
    return types.Range(
        start=types.Position(line=range_[0], character=range_[1]),
        end=types.Position(line=range_[2], character=range_[3]),
    )


def _formatting_options() -> types.FormattingOptions:
    return types.FormattingOptions(tab_size=4, insert_spaces=True)


_POSITION_PARAM_CLASSES: dict[str, type] = {
    "textDocument/hover": types.HoverParams,
    "textDocument/definition": types.DefinitionParams,
    "textDocument/declaration": types.DeclarationParams,
    "textDocument/typeDefinition": types.TypeDefinitionParams,
    "textDocument/implementation": types.ImplementationParams,
    "textDocument/documentHighlight": types.DocumentHighlightParams,
    "textDocument/prepareRename": types.PrepareRenameParams,
    "textDocument/linkedEditingRange": types.LinkedEditingRangeParams,
}


def position_params(
    spec: MethodSpec,
    uri: str,
    position: tuple[int, int],
    *,
    atom_text: str | None = None,
) -> Any:
    """Build typed request params for a position probe method."""
    doc = _text_document(uri)
    pos = _position(position)
    method = spec.method
    if method in _POSITION_PARAM_CLASSES:
        return _POSITION_PARAM_CLASSES[method](text_document=doc, position=pos)
    if method == "textDocument/references":
        return types.ReferenceParams(
            text_document=doc,
            position=pos,
            context=types.ReferenceContext(include_declaration=True),
        )
    if method == "textDocument/completion":
        return types.CompletionParams(
            text_document=doc,
            position=pos,
            context=types.CompletionContext(
                trigger_kind=types.CompletionTriggerKind.Invoked
            ),
        )
    if method == "textDocument/signatureHelp":
        return types.SignatureHelpParams(
            text_document=doc,
            position=pos,
            context=types.SignatureHelpContext(
                trigger_kind=types.SignatureHelpTriggerKind.Invoked,
                is_retrigger=False,
            ),
        )
    if method == "textDocument/rename":
        return types.RenameParams(
            text_document=doc,
            position=pos,
            new_name=atom_text or "",
        )
    raise ValueError(f"not a position probe method: {method}")


def _range_tuple(range_: types.Range | tuple[int, int, int, int] | dict[str, Any]) -> tuple[int, int, int, int]:
    if isinstance(range_, types.Range):
        return (
            range_.start.line,
            range_.start.character,
            range_.end.line,
            range_.end.character,
        )
    if isinstance(range_, dict):
        start = range_["start"]
        end = range_["end"]
        return (start["line"], start["character"], end["line"], end["character"])
    return tuple(range_)  # type: ignore[return-value]


def _overlaps(
    left: tuple[int, int, int, int], right: tuple[int, int, int, int]
) -> bool:
    """Closed-interval overlap on (line, character) endpoints."""
    return not (
        (left[2], left[3]) < (right[0], right[1])
        or (right[2], right[3]) < (left[0], left[1])
    )


def range_params(
    spec: MethodSpec,
    uri: str,
    range_: tuple[int, int, int, int],
    diagnostics: Sequence[dict[str, Any]],
) -> Any:
    """Build typed request params for a range probe method."""
    doc = _text_document(uri)
    rng = _range(range_)
    method = spec.method
    if method == "textDocument/codeAction":
        overlapping = [
            _CONVERTER.structure(diag, types.Diagnostic)
            for diag in diagnostics
            if _overlaps(range_, _range_tuple(diag["range"]))
        ]
        return types.CodeActionParams(
            text_document=doc,
            range=rng,
            context=types.CodeActionContext(diagnostics=overlapping),
        )
    if method == "textDocument/rangeFormatting":
        return types.DocumentRangeFormattingParams(
            text_document=doc,
            range=rng,
            options=_formatting_options(),
        )
    raise ValueError(f"not a range probe method: {method}")


_DOCUMENT_PARAM_CLASSES: dict[str, type] = {
    "textDocument/documentSymbol": types.DocumentSymbolParams,
    "textDocument/diagnostic": types.DocumentDiagnosticParams,
    "textDocument/semanticTokens/full": types.SemanticTokensParams,
    "textDocument/foldingRange": types.FoldingRangeParams,
    "textDocument/codeLens": types.CodeLensParams,
    "textDocument/documentLink": types.DocumentLinkParams,
    "textDocument/documentColor": types.DocumentColorParams,
}


def document_params(
    spec: MethodSpec,
    uri: str,
    *,
    whole_range: tuple[int, int, int, int],
    selection_positions: Sequence[tuple[int, int]] = (),
    query: str | None = None,
) -> Any:
    """Build typed request params for document, selection, or workspace methods."""
    doc = _text_document(uri)
    method = spec.method
    if method in _DOCUMENT_PARAM_CLASSES:
        return _DOCUMENT_PARAM_CLASSES[method](text_document=doc)
    if method == "textDocument/inlayHint":
        return types.InlayHintParams(text_document=doc, range=_range(whole_range))
    if method == "textDocument/formatting":
        return types.DocumentFormattingParams(
            text_document=doc,
            options=_formatting_options(),
        )
    if method == "textDocument/selectionRange":
        return types.SelectionRangeParams(
            text_document=doc,
            positions=[_position(pos) for pos in selection_positions],
        )
    if method == "workspace/symbol":
        return types.WorkspaceSymbolParams(query=query or "")
    raise ValueError(f"not a document/selection/workspace method: {method}")


_RESOLVE_CLASSES: dict[str, type] = {
    "codeLens/resolve": types.CodeLens,
    "inlayHint/resolve": types.InlayHint,
    "documentLink/resolve": types.DocumentLink,
    "completionItem/resolve": types.CompletionItem,
}


def resolve_params(spec: MethodSpec, item: Any) -> Any:
    """Structure a plain resolve item dict into the matching LSProtocol type."""
    cls = _RESOLVE_CLASSES.get(spec.method)
    if cls is None:
        raise ValueError(f"not a resolve method: {spec.method}")
    if isinstance(item, cls):
        return item
    return _CONVERTER.structure(item, cls)
