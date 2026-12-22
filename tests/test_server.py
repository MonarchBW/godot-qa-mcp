"""MCPServer wiring: only handler-backed tools register, flat snake_case schemas.

M2 surface: compact-10 exposes the 8 M1 tools + input_sim + restore (10 total).
project_info and checkpoint_list are qa-full-only (Pro-gated, so they are not
listed here). Tool objects use ``input_schema`` (snake_case) — the v2 SDK
raises AttributeError on ``inputSchema``.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from typing import Any, cast

import pytest
from mcp.server.mcpserver.tools.base import Tool as ServerTool
from mcp.types import Tool

from godot_qa_mcp import handlers
from godot_qa_mcp.plugins import ToolSpec
from godot_qa_mcp.server import _make_pro_adapter, build_registry, build_server

M1_NAMES = {
    "qa_run",
    "qa_capture",
    "qa_apply_patch",
    "scene_tree",
    "node_props",
    "game_state_probe",
    "script_diagnostics",
    "log_tail",
}
M2_COMPACT_NAMES = M1_NAMES | {"input_sim", "restore"}


def _list_tools(preset: str = "compact-10") -> list[Tool]:
    async def go() -> list[Tool]:
        return await build_server(preset).list_tools()

    return asyncio.run(go())


def test_server_registers_exactly_the_m1_plus_m2_compact_surface() -> None:
    names = {t.name for t in _list_tools()}
    assert names == M2_COMPACT_NAMES


def test_core_3_preset_registers_subset() -> None:
    names = {t.name for t in _list_tools("core-3")}
    assert names <= M1_NAMES
    assert len(names) == 3


def test_schemas_are_flat_top_level_objects() -> None:
    by_name = {t.name: t for t in _list_tools()}
    schema: dict[str, Any] = by_name["qa_run"].input_schema
    assert schema["type"] == "object"
    props: dict[str, Any] = schema["properties"]
    assert props["project"]["type"] == "string"
    assert props["mode"]["default"] == "logic"
    assert "project" in schema["required"]
    # No nested "args" wrapper — small local models need flat params.
    assert "args" not in props


def test_node_props_requires_path() -> None:
    by_name = {t.name: t for t in _list_tools()}
    assert by_name["node_props"].input_schema["required"] == ["path"]


def test_qa_full_without_pro_installed_fails_loudly() -> None:
    """Pro boundary: qa-full names Pro engines (history_diff et al.) that only
    the godot-qa-mcp-pro wheel provides. Without Pro installed, build_registry
    must raise with an actionable message — never silently serve a partial
    qa-full surface."""
    with pytest.raises(RuntimeError, match="godot-qa-mcp-pro"):
        build_registry("qa-full")


def test_pro_adapter_builds_typed_schema_from_input_schema() -> None:
    """A plugin spec with ``input_schema`` becomes a real typed MCP tool —
    types, defaults, required, and descriptions all survive into the JSON
    schema. This is the mechanism the Pro wheel relies on to take arguments."""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "baseline": {"type": "string", "description": "baseline png path"},
            "current": {"type": "string", "description": "current png path"},
            "threshold": {"type": "integer", "description": "per-pixel tolerance", "default": 8},
        },
        "required": ["baseline", "current"],
    }
    received: dict[str, Any] = {}

    def handler(args: dict[str, Any]) -> dict[str, Any]:
        received.update(args)
        return {"ok": True}

    spec = ToolSpec(
        name="demo_pro_tool",
        presets=("qa-full",),
        handler=handler,
        description="demo pro tool",
        input_schema=schema,
    )
    wrapper = _make_pro_adapter(spec, handler)
    tool = ServerTool.from_function(wrapper, name=spec.name, description=spec.description)
    params = tool.parameters
    assert params["required"] == ["baseline", "current"]
    assert params["properties"]["baseline"]["type"] == "string"
    assert params["properties"]["baseline"]["description"] == "baseline png path"
    assert params["properties"]["threshold"]["type"] == "integer"
    assert params["properties"]["threshold"]["default"] == 8

    async def go() -> dict[str, Any]:
        return cast("dict[str, Any]", await wrapper(baseline="a.png", current="b.png", threshold=3))

    assert asyncio.run(go()) == {"ok": True}
    assert received == {"baseline": "a.png", "current": "b.png", "threshold": 3}


def test_pro_adapter_maps_object_and_array_types() -> None:
    """object/array schema properties map to dict/list params with sensible
    empty defaults — the stress_input engine relies on this for its actions
    allowlist (object) and keycode/button pools (array)."""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "seed": {"type": "integer", "description": "rng seed"},
            "actions": {"type": "object", "description": "kind -> weight allowlist"},
            "keys": {"type": "array", "description": "keycode pool"},
        },
        "required": ["seed", "actions"],
    }
    received: dict[str, Any] = {}

    def handler(args: dict[str, Any]) -> dict[str, Any]:
        received.update(args)
        return {"ok": True}

    spec = ToolSpec(
        name="demo_storm_tool",
        presets=("qa-full",),
        handler=handler,
        input_schema=schema,
    )
    wrapper = _make_pro_adapter(spec, handler)
    tool = ServerTool.from_function(wrapper, name=spec.name, description="demo")
    params = tool.parameters
    assert params["properties"]["actions"]["type"] == "object"
    assert params["properties"]["keys"]["type"] == "array"

    async def go() -> dict[str, Any]:
        # Omitted params are NOT injected server-side (the __signature__
        # default is declarative for schema derivation); the handler applies
        # its own .get() fallbacks. actions is required -> always present.
        return cast("dict[str, Any]", await wrapper(seed=7, actions={"key": 1.0}))

    assert asyncio.run(go()) == {"ok": True}
    assert received == {"seed": 7, "actions": {"key": 1.0}}


def test_pro_adapter_without_schema_stays_zero_arg() -> None:
    """Backwards-compatible fallback: a schema-less plugin spec still registers
    as a zero-arg tool (the generic path predates input_schema)."""

    def handler(args: dict[str, Any]) -> dict[str, Any]:
        assert args == {}
        return {"ok": True}

    spec = ToolSpec(name="legacy_pro", presets=("qa-full",), handler=handler)
    wrapper = _make_pro_adapter(spec, handler)
    assert list(inspect.signature(wrapper).parameters) == []

    async def go() -> dict[str, Any]:
        return cast("dict[str, Any]", await wrapper())

    assert asyncio.run(go()) == {"ok": True}


def test_call_tool_without_session_reports_clear_error() -> None:
    """scene_tree before qa_run must fail with an actionable message."""
    handlers._session = None  # reset global session state for isolation

    async def go() -> dict[str, Any]:
        server = build_server("compact-10")
        result = await server.call_tool("scene_tree", {})
        text = result.content[0].text
        assert isinstance(text, str)
        payload: dict[str, Any] = json.loads(text)
        return payload

    payload = asyncio.run(go())
    assert payload["ok"] is False
    assert "qa_run" in payload["error"]