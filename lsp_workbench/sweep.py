"""Deterministic capability-gated sweep orchestration over an LSP session."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from lsp_workbench.client import LspSession, Outcome, OutcomeStatus
from lsp_workbench.model import (
    NormalizeContext,
    normalize_diagnostics,
    normalize_result,
)
from lsp_workbench.plan import (
    METHODS,
    CapabilitySnapshot,
    MethodSpec,
    Probe,
    build_plan,
    document_params,
    position_params,
    range_params,
    resolve_params,
)
from lsp_workbench.scrub import WorkspaceScrubber
from lsp_workbench.text import LineIndex

_SERVER_EXITED_MESSAGE = "server exited unexpectedly"
_SERVER_EXITED_ERROR = {"code": None, "message": _SERVER_EXITED_MESSAGE}

_POSITION_METHODS = tuple(m for m in METHODS if m.probe_kind == "position")
_RANGE_METHODS = tuple(m for m in METHODS if m.probe_kind == "range")
_DOCUMENT_METHODS = tuple(m for m in METHODS if m.probe_kind == "document")

_RESOLVE_SOURCE_METHOD = {
    "codeLens/resolve": "textDocument/codeLens",
    "inlayHint/resolve": "textDocument/inlayHint",
    "documentLink/resolve": "textDocument/documentLink",
}

_SOURCE_VERBATIM_KEYS = frozenset({"snippet", "old_text", "new_text"})


@dataclass(frozen=True)
class SweepConfig:
    """Capabilities and limits for one sweep run."""

    timeout: float = 10.0
    concurrency: int = 1
    max_probes: int = 2000
    diagnostics_wait: float = 1.5
    registration_wait: float = 0.5
    allow_external_snippets: bool = False


@dataclass(frozen=True)
class SweepOutput:
    """File reports produced by a sweep and whether the server failed."""

    files: list[dict[str, Any]]
    server_failed: bool


def _normalize_path(path: Path) -> Path:
    return Path(os.path.normpath(os.path.abspath(str(Path(path)))))


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return Path(os.path.relpath(path, root)).as_posix()


def _read_source_preserving_newlines(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def _not_advertised_outcome() -> dict[str, Any]:
    return {"status": "not_advertised", "result": None, "error": None}


def _crash_outcome() -> dict[str, Any]:
    return {"status": "error", "result": None, "error": dict(_SERVER_EXITED_ERROR)}


def _error_outcome(message: str) -> dict[str, Any]:
    return {
        "status": "error",
        "result": None,
        "error": {"code": None, "message": message},
    }


@dataclass
class _FileState:
    scrubber: WorkspaceScrubber
    errors: list[str] = field(default_factory=list)
    failed: bool = False
    crash_recorded: bool = False

    def note_failure(self) -> None:
        self.failed = True
        if not self.crash_recorded:
            self.crash_recorded = True
            self.errors.append(self.scrubber.scrub_text(_SERVER_EXITED_MESSAGE))

    def record_error(self, message: str) -> None:
        self.errors.append(self.scrubber.scrub_text(message))


def _is_crash_outcome(outcome: Outcome) -> bool:
    if outcome.status != OutcomeStatus.ERROR:
        return False
    error = outcome.error
    return (
        isinstance(error, dict)
        and error.get("code") is None
        and error.get("message") == _SERVER_EXITED_MESSAGE
    )


def _scrub_error(scrubber: WorkspaceScrubber, error: Any) -> Any:
    if error is None:
        return None
    return scrubber.scrub(error)


def _scrub_normalized_result(scrubber: WorkspaceScrubber, value: Any) -> Any:
    """Scrub server-derived strings in normalized results, preserving snippets."""
    if isinstance(value, str):
        return scrubber.scrub_text(value)
    if isinstance(value, dict):
        result: dict[Any, Any] = {}
        for key, item in value.items():
            scrubbed_key = (
                scrubber.scrub_text(key) if isinstance(key, str) else key
            )
            if key in _SOURCE_VERBATIM_KEYS:
                result[scrubbed_key] = item
            else:
                result[scrubbed_key] = _scrub_normalized_result(scrubber, item)
        return result
    if isinstance(value, list):
        return [_scrub_normalized_result(scrubber, item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub_normalized_result(scrubber, item) for item in value)
    return value


def _outcome_to_dict(
    method: str,
    outcome: Outcome,
    ctx: NormalizeContext,
    legend: dict[str, Any] | None,
    *,
    document_uri: str,
    state: _FileState,
) -> tuple[dict[str, Any], Any]:
    if outcome.status == OutcomeStatus.OK:
        try:
            normalized = normalize_result(
                method,
                outcome.result,
                ctx,
                legend,
                document_uri=document_uri,
            )
        except Exception as exc:  # defensive: hostile payloads must not abort
            message = state.scrubber.scrub_text(
                f"failed to normalize {method}: {exc}"
            )
            state.errors.append(message)
            return _error_outcome(message), None
        scrubbed = _scrub_normalized_result(state.scrubber, normalized)
        return {"status": "ok", "result": scrubbed, "error": None}, outcome.result
    if outcome.status == OutcomeStatus.ERROR:
        return (
            {
                "status": "error",
                "result": None,
                "error": _scrub_error(state.scrubber, outcome.error),
            },
            None,
        )
    if outcome.status == OutcomeStatus.TIMEOUT:
        return {"status": "timeout", "result": None, "error": None}, None
    if outcome.status == OutcomeStatus.NOT_ADVERTISED:
        return _not_advertised_outcome(), None
    message = state.scrubber.scrub_text(str(outcome.status))
    state.errors.append(message)
    return _error_outcome(message), None


async def _request_outcome(
    session: LspSession,
    method: str,
    params: Any,
    *,
    config: SweepConfig,
    state: _FileState,
    ctx: NormalizeContext,
    legend: dict[str, Any] | None,
    document_uri: str,
) -> tuple[dict[str, Any], Any]:
    if state.failed or not session.alive:
        state.note_failure()
        return _crash_outcome(), None
    outcome = await session.request(method, params, timeout=config.timeout)
    if _is_crash_outcome(outcome) or not session.alive:
        state.note_failure()
    return _outcome_to_dict(
        method,
        outcome,
        ctx,
        legend,
        document_uri=document_uri,
        state=state,
    )


def _semantic_legend(snapshot: CapabilitySnapshot) -> dict[str, Any] | None:
    base = snapshot.base if isinstance(snapshot.base, dict) else {}
    provider = base.get("semanticTokensProvider")
    if isinstance(provider, dict):
        legend = provider.get("legend")
        if isinstance(legend, dict):
            return legend
        if "tokenTypes" in provider or "token_types" in provider:
            return provider
    registered = (
        snapshot.registered if isinstance(snapshot.registered, dict) else {}
    )
    options = registered.get("textDocument/semanticTokens/full")
    if isinstance(options, dict):
        legend = options.get("legend")
        if isinstance(legend, dict):
            return legend
        if "tokenTypes" in options or "token_types" in options:
            return options
    return None


async def _sweep_file(
    session: LspSession,
    file_path: Path,
    language_id: str,
    root: Path,
    scrubber: WorkspaceScrubber,
    config: SweepConfig,
) -> tuple[dict[str, Any], bool]:
    state = _FileState(scrubber)
    snapshot = session.capabilities
    abs_path = _normalize_path(file_path)
    uri = abs_path.as_uri()
    report_uri = scrubber.scrub_text(uri)
    relative_path = _relative_path(abs_path, root)

    source_texts: dict[Path, str] = {}
    index_cache: dict[Path, LineIndex] = {}

    def read_source(path: Path) -> str:
        key = _normalize_path(path)
        if key in source_texts:
            return source_texts[key]
        content = _read_source_preserving_newlines(key)
        source_texts[key] = content
        return content

    try:
        try:
            text = read_source(abs_path)
        except Exception as exc:
            state.record_error(f"failed to read {relative_path}: {exc}")
            text = ""
        index = LineIndex.from_text(text)
        index_cache[abs_path] = index
        ctx = NormalizeContext(
            root=root,
            scrubber=scrubber,
            allow_external_snippets=config.allow_external_snippets,
            index_cache=index_cache,
            read_text=read_source,
        )
        raw_legend = _semantic_legend(snapshot)
        legend = scrubber.scrub(raw_legend) if raw_legend is not None else None
        end_position = index.offset_to_position(len(text))
        whole_range = (0, 0, end_position.line, end_position.character)

        if state.failed or not session.alive:
            state.note_failure()
        else:
            try:
                await session.open_file(abs_path, language_id, text=text)
            except Exception as exc:
                state.record_error(f"failed to open {relative_path}: {exc}")
                state.note_failure()

        if state.failed or not session.alive:
            state.note_failure()
            raw_diagnostics = session.diagnostics_snapshot(abs_path)
        else:
            try:
                raw_diagnostics = await session.wait_diagnostics(abs_path)
            except Exception as exc:
                state.record_error(f"diagnostics barrier failed: {exc}")
                raw_diagnostics = session.diagnostics_snapshot(abs_path)
            if not session.alive and not state.failed:
                state.note_failure()
        try:
            diagnostics = normalize_diagnostics(raw_diagnostics, ctx)
        except Exception as exc:
            state.record_error(f"failed to normalize diagnostics: {exc}")
            diagnostics = []
        diagnostics = _scrub_normalized_result(scrubber, diagnostics)
        diagnostic_ranges = [
            (
                diagnostic["range"]["start"]["line"],
                diagnostic["range"]["start"]["character"],
                diagnostic["range"]["end"]["line"],
                diagnostic["range"]["end"]["character"],
            )
            for diagnostic in diagnostics
        ]

        document_results: dict[str, dict[str, Any]] = {}
        raw_document_results: dict[str, Any] = {}
        for spec in _DOCUMENT_METHODS:
            if not snapshot.supports_spec(spec):
                continue
            try:
                params = document_params(spec, uri, whole_range=whole_range)
            except Exception as exc:
                message = scrubber.scrub_text(
                    f"failed to build {spec.method} params: {exc}"
                )
                state.errors.append(message)
                outcome_dict = _error_outcome(message)
                raw_result = None
            else:
                outcome_dict, raw_result = await _request_outcome(
                    session,
                    spec.method,
                    params,
                    config=config,
                    state=state,
                    ctx=ctx,
                    legend=legend,
                    document_uri=uri,
                )
            document_results[spec.method] = outcome_dict
            if outcome_dict["status"] == OutcomeStatus.OK.value:
                raw_document_results[spec.method] = raw_result

        semantic_tokens: list[dict[str, Any]] = []
        semantic_outcome = document_results.get(
            "textDocument/semanticTokens/full"
        )
        if (
            semantic_outcome is not None
            and semantic_outcome["status"] == OutcomeStatus.OK.value
        ):
            normalized_tokens = semantic_outcome.get("result")
            if isinstance(normalized_tokens, dict):
                raw_tokens = normalized_tokens.get("tokens")
                if isinstance(raw_tokens, list):
                    semantic_tokens = [
                        token for token in raw_tokens if isinstance(token, dict)
                    ]
        token_starts = [
            (token["line"], token["character"])
            for token in semantic_tokens
            if isinstance(token.get("line"), int)
            and isinstance(token.get("character"), int)
        ]

        plan = build_plan(
            text,
            snapshot,
            max_probes=config.max_probes,
            diagnostic_ranges=diagnostic_ranges,
            semantic_token_starts=token_starts,
        )

        if plan.selection_method is not None:
            selection_spec = plan.selection_method
            selection_positions = [
                probe.position
                for probe in plan.positions
                if probe.position is not None
            ]
            try:
                selection_request = document_params(
                    selection_spec,
                    uri,
                    whole_range=whole_range,
                    selection_positions=selection_positions,
                )
            except Exception as exc:
                message = scrubber.scrub_text(
                    f"failed to build {selection_spec.method} params: {exc}"
                )
                state.errors.append(message)
                selection_outcome = _error_outcome(message)
            else:
                selection_outcome, _ = await _request_outcome(
                    session,
                    selection_spec.method,
                    selection_request,
                    config=config,
                    state=state,
                    ctx=ctx,
                    legend=legend,
                    document_uri=uri,
                )
            document_results[selection_spec.method] = selection_outcome

        resolve_results: list[dict[str, Any]] = []
        for resolve_spec in plan.resolve_methods:
            source_method = _RESOLVE_SOURCE_METHOD.get(resolve_spec.method)
            if source_method is None:
                continue
            raw_result = raw_document_results.get(source_method)
            if not isinstance(raw_result, (list, tuple)):
                continue
            for index, item in enumerate(raw_result):
                if not isinstance(item, dict):
                    continue
                try:
                    resolve_request = resolve_params(resolve_spec, item)
                except Exception as exc:
                    message = scrubber.scrub_text(
                        f"failed to build {resolve_spec.method} params: {exc}"
                    )
                    state.errors.append(message)
                    resolve_results.append(
                        {
                            "method": resolve_spec.method,
                            "index": index,
                            "outcome": _error_outcome(message),
                        }
                    )
                    continue
                resolve_outcome, _ = await _request_outcome(
                    session,
                    resolve_spec.method,
                    resolve_request,
                    config=config,
                    state=state,
                    ctx=ctx,
                    legend=legend,
                    document_uri=uri,
                )
                resolve_results.append(
                    {
                        "method": resolve_spec.method,
                        "index": index,
                        "outcome": resolve_outcome,
                    }
                )

        workspace_results: list[dict[str, Any]] = []
        workspace_spec = plan.workspace_query_method
        if workspace_spec is not None:
            for query in plan.workspace_queries:
                try:
                    workspace_request = document_params(
                        workspace_spec,
                        uri,
                        whole_range=whole_range,
                        query=query,
                    )
                except Exception as exc:
                    message = scrubber.scrub_text(
                        f"failed to build {workspace_spec.method} params: {exc}"
                    )
                    state.errors.append(message)
                    workspace_outcome = _error_outcome(message)
                else:
                    workspace_outcome, _ = await _request_outcome(
                        session,
                        workspace_spec.method,
                        workspace_request,
                        config=config,
                        state=state,
                        ctx=ctx,
                        legend=legend,
                        document_uri=uri,
                    )
                workspace_results.append(
                    {"query": query, "outcome": workspace_outcome}
                )

        probe_records: list[tuple[Probe, tuple[MethodSpec, ...]]] = []
        for probe in (*plan.positions, *plan.ranges):
            if probe.kind == "position":
                probe_methods = _POSITION_METHODS
            elif probe.kind == "range":
                probe_methods = _RANGE_METHODS
            else:
                probe_methods = ()
            probe_records.append((probe, probe_methods))

        pending: list[tuple[Probe, MethodSpec]] = [
            (probe, spec)
            for probe, probe_methods in probe_records
            for spec in probe_methods
            if snapshot.supports_spec(spec)
        ]

        async def probe_request(
            probe: Probe, spec: MethodSpec
        ) -> tuple[tuple[str, str], dict[str, Any]]:
            key = (probe.probe_id, spec.method)
            if state.failed or not session.alive:
                state.note_failure()
                return key, _crash_outcome()
            try:
                if probe.kind == "position":
                    if probe.position is None:
                        raise ValueError("position probe has no position")
                    atom_text = probe.atom.text if probe.atom is not None else None
                    params = position_params(
                        spec, uri, probe.position, atom_text=atom_text
                    )
                else:
                    if probe.range is None:
                        raise ValueError("range probe has no range")
                    params = range_params(
                        spec, uri, probe.range, diagnostics
                    )
            except Exception as exc:
                message = scrubber.scrub_text(
                    f"failed to build {spec.method} params: {exc}"
                )
                state.errors.append(message)
                return key, _error_outcome(message)
            outcome_dict, _ = await _request_outcome(
                session,
                spec.method,
                params,
                config=config,
                state=state,
                ctx=ctx,
                legend=legend,
                document_uri=uri,
            )
            return key, outcome_dict

        outcome_map: dict[tuple[str, str], dict[str, Any]] = {}
        if pending:
            if config.concurrency > 1:
                semaphore = asyncio.Semaphore(config.concurrency)

                async def gated_probe_request(
                    probe: Probe, spec: MethodSpec
                ) -> tuple[tuple[str, str], dict[str, Any]]:
                    async with semaphore:
                        return await probe_request(probe, spec)

                gathered = await asyncio.gather(
                    *(gated_probe_request(probe, spec) for probe, spec in pending)
                )
                for key, outcome_dict in gathered:
                    outcome_map[key] = outcome_dict
            else:
                for probe, spec in pending:
                    key, outcome_dict = await probe_request(probe, spec)
                    outcome_map[key] = outcome_dict

        probes_report: list[dict[str, Any]] = []
        for probe, probe_methods in probe_records:
            results: dict[str, dict[str, Any]] = {}
            for spec in probe_methods:
                if snapshot.supports_spec(spec):
                    results[spec.method] = outcome_map[(probe.probe_id, spec.method)]
                else:
                    results[spec.method] = _not_advertised_outcome()
            probes_report.append(
                {
                    "probe_id": probe.probe_id,
                    "kind": probe.kind,
                    "atom_index": (
                        probe.atom.index if probe.atom is not None else None
                    ),
                    "position": (
                        list(probe.position)
                        if probe.position is not None
                        else None
                    ),
                    "range": list(probe.range) if probe.range is not None else None,
                    "results": results,
                }
            )

        summary = {"ok": 0, "error": 0, "timeout": 0, "not_advertised": 0}

        def tally(outcome_dict: dict[str, Any]) -> None:
            status = outcome_dict.get("status")
            if status in summary:
                summary[status] += 1

        for outcome_dict in document_results.values():
            tally(outcome_dict)
        for entry in resolve_results:
            tally(entry["outcome"])
        for entry in workspace_results:
            tally(entry["outcome"])
        for probe_entry in probes_report:
            for outcome_dict in probe_entry["results"].values():
                tally(outcome_dict)
    finally:
        try:
            await session.close_file(abs_path)
        except Exception as exc:
            state.record_error(f"failed to close file: {exc}")

    atoms_report = [
        {
            "index": atom.index,
            "text": atom.text,
            "start": atom.start,
            "end": atom.end,
            "kind": atom.kind,
            "line": atom.line,
            "character": atom.character,
            "end_line": atom.end_line,
            "end_character": atom.end_character,
        }
        for atom in plan.atoms
    ]
    capabilities_report = {
        "base": scrubber.scrub(snapshot.base),
        "registered": scrubber.scrub(snapshot.registered),
        "unprobed": [
            scrubber.scrub_text(item)
            for item in sorted(snapshot.unprobed_capabilities())
        ],
    }
    server_log_report = [
        {"level": entry.level, "message": scrubber.scrub_text(entry.message)}
        for entry in session.server_log
    ]
    errors_report = [scrubber.scrub_text(str(error)) for error in state.errors]
    report = {
        "path": relative_path,
        "uri": report_uri,
        "language_id": language_id,
        "text": text,
        "atoms": atoms_report,
        "capabilities": capabilities_report,
        "initialize_result": scrubber.scrub(session.initialize_result),
        "server_info": scrubber.scrub(session.server_info),
        "server_log": server_log_report,
        "errors": errors_report,
        "diagnostics": diagnostics,
        "semantic_tokens": semantic_tokens,
        "document_results": document_results,
        "resolve_results": resolve_results,
        "workspace_results": workspace_results,
        "probes": probes_report,
        "summary": summary,
        "total_atoms": plan.total_atoms,
        "probes_issued": len(plan.atoms),
        "truncated": plan.truncated,
    }
    return report, state.failed


async def run_sweep(
    session: LspSession,
    files: Sequence[tuple[Path, str]],
    root: Path,
    config: SweepConfig = SweepConfig(),
) -> SweepOutput:
    """Run the capability-gated sweep over ``files`` in deterministic order."""
    root_path = _normalize_path(root)
    scrubber = WorkspaceScrubber(root_path)
    reports: list[dict[str, Any]] = []
    server_failed = False
    for file_path, language_id in files:
        report, failed = await _sweep_file(
            session,
            Path(file_path),
            language_id,
            root_path,
            scrubber,
            config,
        )
        reports.append(report)
        if failed:
            server_failed = True
            break
    return SweepOutput(files=reports, server_failed=server_failed)
