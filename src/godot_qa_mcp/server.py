"""MCP stdio server entry: tool registry, preset gating, Pro drop-in hook.

M1: real MCPServer (mcp>=2.0) over stdio. Each active Free tool is exposed via
a typed named-parameter wrapper (flat top-level input schema — friendly to
small local models) that forwards to the async handler in handlers.py. The
WebSocket bridge is started per-session inside qa_run/qa_capture, so no global
bridge loop is needed here. Pro tools arrive via installed entry points —
never as stubs in this repo.
"""

from __future__ import annotations

import argparse
import inspect
import os
import sys
from collections.abc import Callable
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from . import handlers
from .local_profiles import render as render_profile
from .plugins import ToolHandler, ToolRegistry, ToolSpec, discover_plugins
from .presets import DEFAULT_PRESET, PRESETS, preset_names
from .tools import core_specs

SERVER_NAME = "godot-qa-mcp"


def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(SERVER_NAME)
    except PackageNotFoundError:
        return "0.1.0"


# --- Typed wrappers: one per M1 Free tool, flat input schemas ---------------


async def qa_run(
    project: str,
    mode: str = "logic",
    scene: str = "",
    timeout_seconds: float = 30.0,
    godot_bin: str = "",
) -> dict[str, Any]:
    """Boot the game under test; keep the session live for inspection tools."""
    return await handlers.qa_run(
        {
            "project": project,
            "mode": mode,
            "scene": scene,
            "timeout_seconds": timeout_seconds,
            "godot_bin": godot_bin,
        }
    )


async def qa_capture(
    project: str,
    output: str = "",
    timeout_seconds: float = 30.0,
    godot_bin: str = "",
) -> dict[str, Any]:
    """Capture one render-tick-synced frame (visual mode; xvfb when available)."""
    return await handlers.qa_capture(
        {
            "project": project,
            "output": output,
            "timeout_seconds": timeout_seconds,
            "godot_bin": godot_bin,
        }
    )


async def qa_apply_patch(project: str, diff: str, godot_bin: str = "") -> dict[str, Any]:
    """Apply a unified diff to project files; report post-patch diagnostics."""
    return await handlers.qa_apply_patch({"project": project, "diff": diff, "godot_bin": godot_bin})


async def scene_tree() -> dict[str, Any]:
    """Current scene node tree of the live session (call qa_run first)."""
    return await handlers.scene_tree({})


async def node_props(path: str) -> dict[str, Any]:
    """Properties of one node by path in the live session (e.g. /root/Main)."""
    return await handlers.node_props({"path": path})


async def game_state_probe(keys: str = "") -> dict[str, Any]:
    """Read whitelisted runtime state; keys is a comma-separated list."""
    key_list = [k.strip() for k in keys.split(",") if k.strip()]
    return await handlers.game_state_probe({"keys": key_list})


async def script_diagnostics(
    project: str, max_files: int = 200, godot_bin: str = ""
) -> dict[str, Any]:
    """GDScript diagnostics for every script in the project (offline check)."""
    return await handlers.script_diagnostics(
        {"project": project, "max_files": max_files, "godot_bin": godot_bin}
    )


async def log_tail(lines: int = 200) -> dict[str, Any]:
    """Tail of the live session's stdout/stderr log."""
    return await handlers.log_tail({"lines": lines})


async def input_sim(
    events: list[dict[str, Any]], tick: int = -1
) -> dict[str, Any]:
    """Inject keyboard/mouse/touch input onto physics-frame ticks of the live session.

    Each event is an object: ``{"kind": "key", "keycode": 65, "pressed": true}``,
    ``{"kind": "mouse_button", "button_index": 1, "pressed": true}``,
    ``{"kind": "mouse_motion", "position": [x, y]}``, or a touch event
    ``{"kind": "touch_start"|"touch_end"|"touch_drag", "index": 0, "position": [x, y]}``.
    Optional per-event ``tick_offset`` spaces events across ticks; ``tick`` sets
    the base tick.
    """
    args: dict[str, Any] = {"events": events}
    if tick >= 0:
        args["tick"] = tick
    return await handlers.input_sim(args)


async def project_info(project: str) -> dict[str, Any]:
    """Godot project metadata: name, main scene, autoloads (offline)."""
    return await handlers.project_info({"project": project})


async def checkpoint_list(project: str) -> dict[str, Any]:
    """List file-state checkpoints taken before patches (newest first)."""
    return await handlers.checkpoint_list({"project": project})


async def restore(project: str, checkpoint_id: str) -> dict[str, Any]:
    """Restore the project to a file checkpoint (undo the patch that made it)."""
    return await handlers.restore({"project": project, "checkpoint_id": checkpoint_id})


_WRAPPERS: dict[str, Callable[..., Any]] = {
    "qa_run": qa_run,
    "qa_capture": qa_capture,
    "qa_apply_patch": qa_apply_patch,
    "scene_tree": scene_tree,
    "node_props": node_props,
    "game_state_probe": game_state_probe,
    "script_diagnostics": script_diagnostics,
    "log_tail": log_tail,
    "input_sim": input_sim,
    "project_info": project_info,
    "checkpoint_list": checkpoint_list,
    "restore": restore,
}


def build_registry(preset: str = DEFAULT_PRESET) -> ToolRegistry:
    """Assemble the tool registry: Free core + discovered Pro plugins.

    Registration raises on duplicates, so a Pro package can never silently
    shadow a core tool.
    """
    registry = ToolRegistry()
    for spec in core_specs():
        registry.register(spec)
    for spec in discover_plugins():
        registry.register(spec)
    # Sanity: every name in the active preset must exist (core or Pro).
    for name in preset_names(preset):
        if registry.get(name) is None:
            raise RuntimeError(
                f"preset {preset!r} requires tool {name!r} which is not registered "
                f"(install godot-qa-mcp-pro for Pro tools)"
            )
    return registry


def active_specs(registry: ToolRegistry, preset: str = DEFAULT_PRESET) -> list[ToolSpec]:
    """Specs visible in the active preset, in stable order."""
    allowed = set(preset_names(preset))
    return sorted(
        (t for t in registry.all() if t.name in allowed),
        key=lambda t: t.name,
    )


def preset_from_env() -> str:
    """GODOT_QA_PRESET selects the tool surface (core-3 for tiny local models)."""
    value = os.environ.get("GODOT_QA_PRESET", DEFAULT_PRESET)
    if value not in PRESETS:
        raise KeyError(f"unknown GODOT_QA_PRESET {value!r}; known: {sorted(PRESETS)}")
    return value


def build_server(preset: str = DEFAULT_PRESET) -> MCPServer:
    """MCPServer exposing every active spec that has a handler.

    Free tools (M1 + M2: run/capture/patch/inspect/input_sim/history/
    project_info) register via their typed wrapper. Pro tools arrive through
    ``_make_pro_adapter`` once the Pro wheel is installed. Specs that are
    declared but have no handler and no wrapper simply do not appear in
    list_tools.
    """
    registry = build_registry(preset)
    server = MCPServer(name=SERVER_NAME, version=_package_version())
    for spec in active_specs(registry, preset):
        handler = spec.handler
        if handler is None:
            continue
        wrapper = _WRAPPERS.get(spec.name)
        if wrapper is None:
            # Pro drop-in tools: adapt the dict handler to a zero-arg callable.
            wrapper = _make_pro_adapter(spec, handler)
        server.add_tool(wrapper, name=spec.name, description=spec.description)
    return server


def _make_pro_adapter(spec: ToolSpec, handler: ToolHandler) -> Callable[..., Any]:
    """Wrap a Pro dict-handler as an MCP tool.

    With ``spec.input_schema`` the wrapper carries a typed signature built via
    ``inspect.Signature`` + ``Annotated[type, Field(description=...)]``, so the
    SDK derives a real JSON schema (types, defaults, descriptions) — plugin
    tools take arguments exactly like Free tools. Without a schema the wrapper
    stays a zero-arg callable (generic fallback). The handler always receives
    a plain dict of validated kwargs.
    """
    schema = spec.input_schema
    if schema is None:

        async def _adapted_zero() -> Any:
            result: Any = handler({})
            if hasattr(result, "__await__"):
                return await result
            return result

        _adapted_zero.__name__ = spec.name
        _adapted_zero.__qualname__ = spec.name
        return _adapted_zero

    properties: dict[str, Any] = dict(schema.get("properties", {}))
    required: set[str] = set(schema.get("required", []))
    params: list[inspect.Parameter] = []
    annotations: dict[str, Any] = {}
    for name, prop in properties.items():
        raw_prop: Any = prop
        py_type: Any = _JSON_TYPES.get(str(raw_prop.get("type", "string")), str)
        field_kwargs: dict[str, Any] = {"description": str(raw_prop.get("description", ""))}
        if name in required:
            annotation: Any = Annotated[py_type, Field(**field_kwargs)]
            annotations[name] = annotation
            params.append(
                inspect.Parameter(
                    name,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    annotation=annotation,
                )
            )
        else:
            default: Any = raw_prop.get("default", _EMPTY_DEFAULTS.get(py_type, ""))
            field_kwargs["default"] = default
            annotation = Annotated[py_type, Field(**field_kwargs)]
            annotations[name] = annotation
            params.append(
                inspect.Parameter(
                    name,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    annotation=annotation,
                    default=default,
                )
            )

    signature = inspect.Signature(params)

    async def _adapted_typed(**kwargs: Any) -> Any:
        result: Any = handler(dict(kwargs))
        if hasattr(result, "__await__"):
            return await result
        return result

    _adapted_typed.__name__ = spec.name
    _adapted_typed.__qualname__ = spec.name
    _adapted_typed.__signature__ = signature
    _adapted_typed.__annotations__ = annotations
    if spec.description:
        _adapted_typed.__doc__ = spec.description
    return _adapted_typed


_JSON_TYPES: dict[str, Any] = {
    "string": str,
    "number": float,
    "integer": int,
    "boolean": bool,
    "object": dict,
    "array": list,
}

# Sensible empty defaults per Python type when a schema property omits one.
_EMPTY_DEFAULTS: dict[Any, Any] = {str: "", int: 0, float: 0.0, bool: False, dict: {}, list: []}


_CLI_HELP_EPILOG = """environment:
  GODOT_QA_PRESET   tool surface: core-3 | compact-10 (default) | qa-full

default mode (no flags) runs the MCP server over stdio and blocks until the
client disconnects; --help and --version exit immediately without starting it."""


def _build_cli_parser() -> argparse.ArgumentParser:
    """CLI surface for --help/--version.

    ``--emit-config`` is declared here only so the help text lists it; main()
    handles it before parsing (its exit-2 unknown-client contract stays intact).
    ``parse_known_args`` ignores unknown flags, so anything that is not a
    help/version request still falls through to the stdio server as before.
    """
    parser = argparse.ArgumentParser(
        prog=SERVER_NAME,
        description=(
            "Local-first AI QA & playtest toolkit for Godot 4.7+. "
            "Serve the active preset over MCP stdio until the client disconnects."
        ),
        epilog=_CLI_HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--emit-config",
        metavar="{opencode,cline}",
        nargs="?",
        const="",
        default=None,
        help="print a ready-to-paste MCP client config and exit (no serving)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{SERVER_NAME} {_package_version()}",
        help="print the version and exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Console-script entry: serve the active preset over stdio until closed.

    ``--emit-config CLIENT`` (CLIENT: opencode|cline) prints a ready-to-paste
    MCP client config for the selected preset and exits without serving —
    the one-click onboarding path for local-model users (local_profiles).
    ``--help``/``-h`` and ``--version`` likewise exit immediately *before*
    the stdio loop starts, so the CLI never hangs waiting on stdin for them.
    """
    args = sys.argv[1:] if argv is None else list(argv)
    if args and args[0] == "--emit-config":
        client = args[1] if len(args) > 1 else ""
        try:
            preset = preset_from_env()
        except KeyError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        try:
            print(render_profile(client, preset))
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        return 0
    # Help/version must not fall through to server.run("stdio") — argparse
    # raises SystemExit(0) for both; unknown flags are ignored, keeping the
    # default behavior (block on stdio until the client disconnects).
    _build_cli_parser().parse_known_args(args)
    preset = preset_from_env()
    server = build_server(preset)
    server.run("stdio")  # sync: wraps anyio.run(run_stdio_async); exits on stdin close
    return 0


def tool_names(preset: str = DEFAULT_PRESET) -> list[str]:
    return [t.name for t in active_specs(build_registry(preset), preset)]
