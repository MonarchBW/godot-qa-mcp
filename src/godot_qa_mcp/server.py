"""MCP stdio server entry: tool registry, preset gating, Pro drop-in hook.

M1: real MCPServer (mcp>=2.0) over stdio. Each active Free tool is exposed via
a typed named-parameter wrapper (flat top-level input schema — friendly to
small local models) that forwards to the async handler in handlers.py. The
WebSocket bridge is started per-session inside qa_run/qa_capture, so no global
bridge loop is needed here. Pro tools arrive via installed entry points —
never as stubs in this repo.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import handlers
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


_WRAPPERS: dict[str, Callable[..., Any]] = {
    "qa_run": qa_run,
    "qa_capture": qa_capture,
    "qa_apply_patch": qa_apply_patch,
    "scene_tree": scene_tree,
    "node_props": node_props,
    "game_state_probe": game_state_probe,
    "script_diagnostics": script_diagnostics,
    "log_tail": log_tail,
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
    """MCPServer exposing every active spec that has an M1 handler.

    Specs without handlers (M2: input_sim, restore, checkpoint_list,
    project_info) stay declared-but-unregistered — they simply do not appear
    in list_tools until their milestone lands.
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
    """Wrap a Pro dict-handler as an MCP tool (Pro surface is M2+; keep generic)."""

    async def _adapted() -> Any:
        result: Any = handler({})
        if hasattr(result, "__await__"):
            return await result
        return result

    _adapted.__name__ = spec.name
    _adapted.__qualname__ = spec.name
    return _adapted


def main() -> int:
    """Console-script entry: serve the active preset over stdio until closed."""
    preset = preset_from_env()
    server = build_server(preset)
    server.run("stdio")  # sync: wraps anyio.run(run_stdio_async); exits on stdin close
    return 0


def tool_names(preset: str = DEFAULT_PRESET) -> list[str]:
    return [t.name for t in active_specs(build_registry(preset), preset)]
