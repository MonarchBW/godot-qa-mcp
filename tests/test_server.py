"""MCPServer wiring: only handler-backed tools register, flat snake_case schemas.

M2 surface: compact-10 exposes the 8 M1 tools + input_sim + restore (10 total).
project_info and checkpoint_list are qa-full-only (Pro-gated, so they are not
listed here). Tool objects use ``input_schema`` (snake_case) — the v2 SDK
raises AttributeError on ``inputSchema``.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from mcp.types import Tool

from godot_qa_mcp import handlers
from godot_qa_mcp.server import build_registry, build_server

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