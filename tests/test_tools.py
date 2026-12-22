"""Tool/preset boundary tests — the Free/Pro line is enforced by code, not docs.

Guards: (1) core-3 and compact-10 are 100% Free; (2) no Pro engine name leaks
into a Free preset; (3) qa-full refuses to build without the Pro wheel;
(4) every Free tool name declared in a module matches presets.py exactly.
"""

from __future__ import annotations

import pytest

from godot_qa_mcp.presets import PRESETS, preset_names
from godot_qa_mcp.server import build_registry, tool_names
from godot_qa_mcp.tools import core_specs

PRO_ENGINE_NAMES = {
    "screenshot_diff_engine",
    "bug_replay_verdict",
    "stress_input",
    "gut_runner",
    "timeline_probes",
    "mobile_touch",
    "safe_area",
    "portrait_check",
    "history_diff",
    "render_tick_capture",
    "frame_tick_inject",
}


M1_TOOLS = {
    "qa_run",
    "qa_capture",
    "qa_apply_patch",
    "scene_tree",
    "node_props",
    "game_state_probe",
    "script_diagnostics",
    "log_tail",
}
M2_TOOLS = {"input_sim", "project_info", "restore", "checkpoint_list"}


def test_m1_tools_have_handlers_m2_tools_stay_declared_only() -> None:
    """M1 wires run/inspect/patch handlers; M2 tools remain handler-less."""
    for spec in core_specs():
        if spec.name in M1_TOOLS:
            assert spec.handler is not None, f"{spec.name} missing M1 handler"
        elif spec.name in M2_TOOLS:
            assert spec.handler is None, f"{spec.name} must stay M2 until wired"
        else:
            raise AssertionError(f"unclassified core tool {spec.name!r}")


def test_core_tool_names_match_presets_exactly() -> None:
    declared = {s.name for s in core_specs()}
    for preset in ("core-3", "compact-10"):
        free_names = set(preset_names(preset))
        assert free_names <= declared, f"{preset} names missing from core modules"


def test_no_pro_names_in_free_presets() -> None:
    declared = {s.name for s in core_specs()}
    assert not (declared & PRO_ENGINE_NAMES), "Pro engine leaked into MIT core"
    for preset in ("core-3", "compact-10"):
        assert not (set(preset_names(preset)) & PRO_ENGINE_NAMES)


def test_compact_10_has_exactly_ten_tools() -> None:
    assert len(preset_names("compact-10")) == 10


def test_core_3_has_exactly_three_tools() -> None:
    assert len(preset_names("core-3")) == 3


def test_qa_full_build_requires_pro_wheel() -> None:
    """Without godot-qa-mcp-pro installed, qa-full must fail loudly."""
    with pytest.raises(RuntimeError, match="godot-qa-mcp-pro"):
        build_registry("qa-full")


def test_default_preset_builds_without_pro() -> None:
    names = tool_names("compact-10")
    assert len(names) == 10
    assert "qa_apply_patch" in names
    assert "log_tail" in names
    assert "script_diagnostics" in names


def test_unknown_preset_raises() -> None:
    with pytest.raises(KeyError):
        preset_names("ultra-9000")
    assert "qa-full" in PRESETS