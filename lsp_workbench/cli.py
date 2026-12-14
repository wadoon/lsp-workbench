"""Command-line interface for lspwb: servers listing and report rendering."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from lsp_workbench.client import LspSession, LspStartError
from lsp_workbench.config import (
    ConfigError,
    ServerPreset,
    load_presets,
    resolve_server,
)
from lsp_workbench.render import render_report
from lsp_workbench.sweep import SweepConfig, SweepOutput, run_sweep


class CliUsageError(ValueError):
    """Raised for invalid command-line values or combinations."""


SCREENSHOT_TIMEOUT = 60.0


# -- argument parsing -------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lspwb")
    subparsers = parser.add_subparsers(dest="command")

    servers = subparsers.add_parser(
        "servers", help="List configured language servers"
    )
    servers.add_argument(
        "--config",
        metavar="FILE",
        default=None,
        help="TOML config file (default: ./lsp-workbench.toml if present)",
    )
    servers.set_defaults(handler=_cmd_servers)

    render = subparsers.add_parser("render", help="Render LSP reports")
    server_group = render.add_mutually_exclusive_group()
    server_group.add_argument(
        "--server", metavar="NAME", help="Configured server preset name"
    )
    server_group.add_argument(
        "--server-cmd", metavar="CMD", help="Ad-hoc server command line"
    )
    render.add_argument(
        "--language-id", dest="language_id", metavar="ID", default=None
    )
    render.add_argument(
        "--root", metavar="DIR", default=None, help="Workspace root (default: cwd)"
    )
    render.add_argument(
        "--config",
        metavar="FILE",
        default=None,
        help="TOML config file (default: ./lsp-workbench.toml if present)",
    )
    render.add_argument(
        "--init-options",
        dest="init_options",
        metavar="JSON",
        default=None,
        help="JSON object overriding initializationOptions",
    )
    render.add_argument(
        "--settings",
        metavar="JSON",
        default=None,
        help="JSON object overriding workspace configuration settings",
    )
    render.add_argument(
        "--out",
        metavar="DIR",
        default="./lsp-report",
        help="Output directory (default: ./lsp-report)",
    )
    render.add_argument(
        "--timeout", type=float, default=10.0, metavar="SECS"
    )
    render.add_argument("--concurrency", type=int, default=1, metavar="N")
    render.add_argument(
        "--max-probes", dest="max_probes", type=int, default=2000, metavar="N"
    )
    render.add_argument(
        "--diagnostics-wait-ms",
        dest="diagnostics_wait_ms",
        type=int,
        default=1500,
        metavar="MS",
    )
    render.add_argument(
        "--registration-wait-ms",
        dest="registration_wait_ms",
        type=int,
        default=500,
        metavar="MS",
    )
    render.add_argument(
        "--external-snippets", dest="external_snippets", action="store_true"
    )
    render.add_argument("--show-all", dest="show_all", action="store_true")
    render.add_argument("--select", metavar="METHOD@LINE:COL", default=None)
    render.add_argument("--position", metavar="LINE:COL", default=None)
    render.add_argument("--method", metavar="METHOD", default=None)
    render.add_argument("--action", metavar="INDEX|TITLE", default=None)
    render.add_argument(
        "--action-at", dest="action_at", metavar="LINE:COL", default=None
    )
    render.add_argument(
        "--screenshot", metavar="FILE.png", default=None
    )
    render.add_argument("--chrome", metavar="PATH", default=None)
    render.add_argument(
        "--viewport", metavar="WxH", default="1440x900"
    )
    render.add_argument(
        "--raw-json", dest="raw_json", metavar="FILE", default=None
    )
    render.add_argument("files", nargs="*", metavar="FILE")
    render.set_defaults(handler=_cmd_render)
    return parser


# -- state / position parsing ----------------------------------------------


def parse_position(text: str) -> tuple[int, int]:
    """Parse a 0-based ``LINE:COL`` position string."""
    if not isinstance(text, str):
        raise CliUsageError("position must be a LINE:COL string")
    match = re.fullmatch(r"(\d+):(\d+)", text)
    if match is None:
        raise CliUsageError(
            f"invalid position {text!r}; expected 0-based LINE:COL"
        )
    return int(match.group(1)), int(match.group(2))


def _parse_action_value(text: str) -> int | str:
    if not isinstance(text, str) or text == "":
        raise CliUsageError("--action must not be empty")
    if re.fullmatch(r"-?\d+", text):
        value = int(text)
        if value < 0:
            raise CliUsageError("--action index must be non-negative")
        return value
    return text


def parse_state(args: argparse.Namespace) -> dict[str, Any] | None:
    """Translate CLI selection flags into the renderer state dictionary.

    An ``--action TITLE`` value is returned as a string in ``action``; the
    renderer state is finalized to an integer index after the sweep when the
    code actions are known.
    """
    show_all = bool(getattr(args, "show_all", False))
    select = getattr(args, "select", None)
    position_text = getattr(args, "position", None)
    method = getattr(args, "method", None)
    action_text = getattr(args, "action", None)
    action_at_text = getattr(args, "action_at", None)

    selection_flags_present = any(
        value is not None
        for value in (select, position_text, method, action_text, action_at_text)
    )
    if show_all and selection_flags_present:
        raise CliUsageError("--show-all conflicts with selection flags")
    if show_all:
        return {"mode": "all"}

    if select is not None:
        if (
            position_text is not None
            or method is not None
            or action_text is not None
            or action_at_text is not None
        ):
            raise CliUsageError(
                "--select conflicts with --position/--method/--action/--action-at"
            )
        if "@" not in select:
            raise CliUsageError(
                "--select must have the form METHOD@LINE:COL"
            )
        method_part, position_part = select.rsplit("@", 1)
        if not method_part:
            raise CliUsageError("--select method must not be empty")
        line, character = parse_position(position_part)
        return {
            "mode": "selection",
            "line": line,
            "character": character,
            "method": method_part,
            "action": None,
        }

    if action_at_text is not None and action_text is None:
        raise CliUsageError("--action-at requires --action")

    if method is not None and method == "":
        raise CliUsageError("--method must not be empty")

    if action_text is not None:
        anchor_text = (
            action_at_text if action_at_text is not None else position_text
        )
        if anchor_text is None:
            raise CliUsageError("--action requires --action-at or --position")
        line, character = parse_position(anchor_text)
        action_value = _parse_action_value(action_text)
        return {
            "mode": "selection",
            "line": line,
            "character": character,
            "method": method,
            "action": action_value,
        }

    if position_text is not None:
        line, character = parse_position(position_text)
        if method is None:
            raise CliUsageError(
                "--position requires --method unless --action is given"
            )
        return {
            "mode": "selection",
            "line": line,
            "character": character,
            "method": method,
            "action": None,
        }

    if method is not None:
        raise CliUsageError(
            "--method requires --select, --position, or --action"
        )
    return None


def _parse_json_object(text: str, label: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliUsageError(f"{label} must be valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise CliUsageError(f"{label} must be a JSON object")
    return value


def _parse_viewport(text: str) -> tuple[int, int]:
    if not isinstance(text, str):
        raise CliUsageError("--viewport must have the form WxH")
    match = re.fullmatch(r"(\d+)[xX](\d+)", text)
    if match is None:
        raise CliUsageError(
            f"invalid --viewport {text!r}; expected WxH with positive integers"
        )
    width = int(match.group(1))
    height = int(match.group(2))
    if width <= 0 or height <= 0:
        raise CliUsageError(
            f"invalid --viewport {text!r}; width and height must be positive"
        )
    return width, height


def _resolve_config_path(args: argparse.Namespace) -> Path | None:
    explicit = getattr(args, "config", None)
    if explicit is not None:
        return Path(explicit)
    default = Path("lsp-workbench.toml")
    return default if default.is_file() else None


# -- chrome / screenshots ---------------------------------------------------


def _is_executable_file(path: str) -> bool:
    if not path:
        return False
    candidate = Path(path)
    try:
        return candidate.is_file() and os.access(candidate, os.X_OK)
    except OSError:
        return False


def find_chrome(explicit: str | None) -> str | None:
    """Find a Chrome/Chromium executable: explicit, ``$CHROME``, then PATH."""
    if explicit is not None:
        return explicit if _is_executable_file(explicit) else None
    env_chrome = os.environ.get("CHROME")
    if env_chrome:
        if _is_executable_file(env_chrome):
            return env_chrome
        found = shutil.which(env_chrome)
        if found and _is_executable_file(found):
            return found
    for name in ("chromium", "google-chrome", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def take_screenshot(
    html_path: Path,
    png_path: Path,
    chrome: str,
    viewport: str,
    *,
    timeout: float | None = None,
) -> None:
    """Capture ``html_path`` into ``png_path`` with headless Chrome."""
    width, height = _parse_viewport(viewport)
    effective_timeout = SCREENSHOT_TIMEOUT if timeout is None else timeout
    png_path = Path(png_path)
    try:
        png_path.parent.mkdir(parents=True, exist_ok=True)
        png_path.unlink(missing_ok=True)
    except OSError as exc:
        raise RuntimeError(f"cannot prepare screenshot path: {exc}") from exc
    command = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        f"--window-size={width},{height}",
        f"--screenshot={png_path}",
        Path(html_path).resolve().as_uri(),
    ]

    def cleanup_partial() -> None:
        try:
            png_path.unlink(missing_ok=True)
        except OSError:
            pass

    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=effective_timeout,
        )
    except subprocess.TimeoutExpired as exc:
        cleanup_partial()
        raise RuntimeError(
            f"Chrome timed out after {effective_timeout:g}s"
        ) from exc
    except OSError as exc:
        cleanup_partial()
        raise RuntimeError(f"failed to run Chrome {chrome!r}: {exc}") from exc
    if proc.returncode != 0:
        cleanup_partial()
        detail = (proc.stderr or proc.stdout or "").strip()
        message = f"Chrome exited with status {proc.returncode}"
        if detail:
            message += f": {detail}"
        raise RuntimeError(message)
    if not png_path.is_file():
        cleanup_partial()
        raise RuntimeError(f"Chrome did not create screenshot {png_path}")


# -- action title resolution ------------------------------------------------


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _int_value(value: Any, default: int = 0) -> int:
    number = _int_or_none(value)
    return default if number is None else number


def _selection_probes(
    report: Mapping[str, Any], line: int, character: int
) -> list[dict[str, Any]]:
    """Match the renderer's probe ordering for a selected position."""
    probes = report.get("probes")
    if not isinstance(probes, list):
        return []
    exact_position: list[dict[str, Any]] = []
    range_start: list[dict[str, Any]] = []
    range_contains: list[dict[str, Any]] = []
    for probe in probes:
        if not isinstance(probe, dict):
            continue
        if probe.get("kind") == "position":
            position = probe.get("position")
            if (
                isinstance(position, list)
                and len(position) >= 2
                and _int_value(position[0]) == line
                and _int_value(position[1]) == character
            ):
                exact_position.append(probe)
            continue
        range_value = probe.get("range")
        if isinstance(range_value, list) and len(range_value) >= 4:
            sl = _int_value(range_value[0])
            sc = _int_value(range_value[1])
            el = _int_value(range_value[2], sl)
            ec = _int_value(range_value[3], sc)
            if sl == line and sc == character:
                range_start.append(probe)
            elif (sl, sc) <= (line, character) <= (el, ec):
                range_contains.append(probe)
    return exact_position + range_start + range_contains


def _probe_action_lists(
    probe: dict[str, Any],
) -> list[tuple[str, list[Any]]]:
    results = probe.get("results")
    if not isinstance(results, dict):
        return []
    found: list[tuple[str, list[Any]]] = []
    for method in sorted(key for key in results if isinstance(key, str)):
        outcome = results.get(method)
        if not isinstance(outcome, dict) or outcome.get("status") != "ok":
            continue
        result = outcome.get("result")
        if not isinstance(result, dict) or result.get("kind") != "code_actions":
            continue
        actions = result.get("actions")
        if isinstance(actions, list):
            found.append((method, actions))
    return found


def _renderer_action_at(
    probes: Sequence[dict[str, Any]], action_index: int
) -> dict[str, Any] | None:
    """Mirror render._find_action to verify an index points at the action."""
    for probe in probes:
        for _method, actions in _probe_action_lists(probe):
            for index, action in enumerate(actions):
                if isinstance(action, dict) and index == action_index:
                    return action
    return None


def _resolve_action_title(
    reports: Sequence[Mapping[str, Any]],
    line: int,
    character: int,
    title: str,
) -> int | None:
    for report in reports:
        probes = _selection_probes(report, line, character)
        if not probes:
            continue
        for probe in probes:
            for _method, actions in _probe_action_lists(probe):
                for index, action in enumerate(actions):
                    if not isinstance(action, dict):
                        continue
                    if action.get("title") != title:
                        continue
                    resolved = _renderer_action_at(probes, index)
                    if resolved is not None and resolved.get("title") == title:
                        return index
    return None


# -- command handlers -------------------------------------------------------


def _cmd_servers(args: argparse.Namespace) -> int:
    presets = load_presets(_resolve_config_path(args))
    for name in sorted(presets):
        preset = presets[name]
        print(f"{name}\t{' '.join(preset.command)}")
    return 0


async def _run_session(
    preset: ServerPreset,
    root: Path,
    files: Sequence[tuple[Path, str]],
    sweep_config: SweepConfig,
    initialization_options: dict[str, Any] | None,
    settings: dict[str, Any] | None,
) -> SweepOutput:
    session = LspSession(
        preset,
        root,
        timeout=sweep_config.timeout,
        diagnostics_wait=sweep_config.diagnostics_wait,
        registration_wait=sweep_config.registration_wait,
        initialization_options=initialization_options,
        settings=settings,
    )
    try:
        await session.start()
        return await run_sweep(session, files, root, sweep_config)
    finally:
        try:
            await session.stop()
        except Exception as exc:
            print(
                f"lspwb: warning: failed to stop server: {exc}",
                file=sys.stderr,
            )


def _report_path(report: Any) -> str | None:
    if not isinstance(report, dict):
        return None
    path = report.get("path")
    if isinstance(path, str) and path:
        return path
    return None


def _cmd_render(args: argparse.Namespace) -> int:
    raw_files = list(args.files or [])
    if not raw_files:
        print("lspwb: no files matched", file=sys.stderr)
        return 4

    config_path = _resolve_config_path(args)
    presets = load_presets(config_path)
    preset = resolve_server(
        args.server,
        args.server_cmd,
        args.language_id,
        presets,
    )

    root = (
        Path(args.root).resolve()
        if args.root is not None
        else Path.cwd().resolve()
    )
    if not root.is_dir():
        raise CliUsageError(f"--root is not a directory: {args.root}")

    resolved_files: list[Path] = []
    for raw in raw_files:
        candidate = Path(raw)
        if not candidate.is_file():
            raise CliUsageError(f"input file is not a regular file: {raw}")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            raise CliUsageError(f"input file is outside --root: {raw}")
        resolved_files.append(resolved)

    if args.screenshot is not None and len(resolved_files) != 1:
        raise CliUsageError("--screenshot requires exactly one input file")

    initialization_options = (
        _parse_json_object(args.init_options, "--init-options")
        if args.init_options is not None
        else None
    )
    settings = (
        _parse_json_object(args.settings, "--settings")
        if args.settings is not None
        else None
    )

    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise CliUsageError("--timeout must be a positive number")
    if args.concurrency < 1:
        raise CliUsageError("--concurrency must be at least 1")
    if args.max_probes < 0:
        raise CliUsageError("--max-probes must be non-negative")
    if args.diagnostics_wait_ms < 0:
        raise CliUsageError("--diagnostics-wait-ms must be non-negative")
    if args.registration_wait_ms < 0:
        raise CliUsageError("--registration-wait-ms must be non-negative")
    _parse_viewport(args.viewport)

    state = parse_state(args)

    chrome: str | None = None
    if args.screenshot is not None:
        chrome = find_chrome(args.chrome)
        if chrome is None:
            print(
                "lspwb: Chrome/Chromium not found (use --chrome or set CHROME)",
                file=sys.stderr,
            )
            return 5

    sweep_config = SweepConfig(
        timeout=args.timeout,
        concurrency=args.concurrency,
        max_probes=args.max_probes,
        diagnostics_wait=args.diagnostics_wait_ms / 1000.0,
        registration_wait=args.registration_wait_ms / 1000.0,
        allow_external_snippets=bool(args.external_snippets),
    )
    files = [(path, preset.language_id) for path in resolved_files]
    try:
        output = asyncio.run(
            _run_session(
                preset,
                root,
                files,
                sweep_config,
                initialization_options,
                settings,
            )
        )
    except LspStartError as exc:
        print(f"lspwb: server failed to start: {exc}", file=sys.stderr)
        return 3

    if not output.files:
        print("lspwb: server produced no file reports", file=sys.stderr)
        if output.server_failed:
            return 3
        return 5 if args.screenshot is not None else 2

    report_paths: list[tuple[dict[str, Any], str]] = []
    for report in output.files:
        relative = _report_path(report)
        if relative is None:
            print(
                "lspwb: file report is missing its workspace-relative path",
                file=sys.stderr,
            )
            if output.server_failed:
                return 3
            return 5 if args.screenshot is not None else 2
        report_paths.append((report, relative))

    if (
        state is not None
        and state.get("mode") == "selection"
        and isinstance(state.get("action"), str)
    ):
        title = state["action"]
        resolved_action = _resolve_action_title(
            output.files, state["line"], state["character"], title
        )
        if resolved_action is None:
            print(
                f"lspwb: no code action titled {title!r} at "
                f"{state['line']}:{state['character']}",
                file=sys.stderr,
            )
            return 2
        state = {**state, "action": resolved_action}

    out_dir = Path(args.out)
    rendered_reports: dict[str, str] = {
        relative: relative + ".html" for _report, relative in report_paths
    }

    try:
        for report, relative in report_paths:
            output_relative = relative + ".html"
            html = render_report(
                report,
                state=state,
                rendered_reports=rendered_reports,
                output_relative=output_relative,
            )
            target = out_dir / output_relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(html, encoding="utf-8")
        if args.raw_json is not None:
            raw_path = Path(args.raw_json)
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"files": output.files}
            raw_path.write_text(
                json.dumps(payload, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
    except OSError as exc:
        print(f"lspwb: failed to write output: {exc}", file=sys.stderr)
        return 2

    if args.screenshot is not None:
        html_path = out_dir / (report_paths[0][1] + ".html")
        png_path = Path(args.screenshot)
        try:
            take_screenshot(
                html_path,
                png_path,
                chrome or "",
                args.viewport,
            )
        except Exception as exc:
            print(f"lspwb: screenshot failed: {exc}", file=sys.stderr)
            return 5

    counts = {"ok": 0, "error": 0, "timeout": 0, "not_advertised": 0}
    for report in output.files:
        summary = report.get("summary")
        if not isinstance(summary, dict):
            continue
        for key in counts:
            value = summary.get(key, 0)
            if isinstance(value, int):
                counts[key] += value
    print(
        f"lspwb: rendered {len(output.files)} file(s) to {out_dir}; "
        f"ok={counts['ok']} error={counts['error']} "
        f"timeout={counts['timeout']} not_advertised={counts['not_advertised']}",
        file=sys.stderr,
    )
    if output.server_failed:
        print(
            "lspwb: server failed during sweep; partial reports written",
            file=sys.stderr,
        )
        return 3
    return 0


# -- entry point ------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if exc.code is None:
            return 0
        return exc.code if isinstance(exc.code, int) else 1
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_usage(sys.stderr)
        return 2
    try:
        return handler(args)
    except (CliUsageError, ConfigError) as exc:
        print(f"lspwb: {exc}", file=sys.stderr)
        return 2
