"""Preset gating: core-3 / compact-10 / qa-full tool surfaces.

Local-model token budgeting: tiny-context models get 3 tools; mid-context get 10;
full QA sessions get ~22. Presets are name-based gates over the ToolRegistry.
"""

from __future__ import annotations

PRESETS: dict[str, tuple[str, ...]] = {
    "core-3": (
        "qa_run",
        "qa_capture",
        "qa_apply_patch",
    ),
    "compact-10": (
        "qa_run",
        "qa_capture",
        "qa_apply_patch",
        "scene_tree",
        "node_props",
        "script_diagnostics",
        "log_tail",
        "input_sim",
        "game_state_probe",
        "restore",
    ),
    # qa-full is Pro-gated as a whole (plan §4/§12): its extra tools live in the
    # godot-qa-mcp-pro wheel via entry points. The core only declares the gate.
    "qa-full": (
        "qa_run",
        "qa_capture",
        "qa_apply_patch",
        "scene_tree",
        "node_props",
        "script_diagnostics",
        "log_tail",
        "input_sim",
        "game_state_probe",
        "restore",
        "checkpoint_list",
        "history_diff",
        "render_tick_capture",
        "frame_tick_inject",
        "project_info",
        "screenshot_diff_engine",
        "bug_replay_verdict",
        "stress_input",
        "gut_runner",
        "timeline_probes",
        "mobile_touch",
        "safe_area",
        "portrait_check",
    ),
}

DEFAULT_PRESET = "compact-10"


def preset_names(preset: str) -> tuple[str, ...]:
    if preset not in PRESETS:
        raise KeyError(f"unknown preset {preset!r}; known: {sorted(PRESETS)}")
    return PRESETS[preset]


def is_pro_preset(preset: str) -> bool:
    """qa-full includes Pro engines; core serves it only if Pro is installed."""
    return preset == "qa-full"