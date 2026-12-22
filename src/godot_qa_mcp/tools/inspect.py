"""Inspection tools: scene_tree, node_props, project_info, game_state_probe,
script_diagnostics, log_tail.

script_diagnostics + log_tail are the Free observation primitives (v3 errata:
they replace screenshot_diff/bug_replay_status in compact-10). scene_tree /
node_props / game_state_probe query the LIVE session booted by qa_run.
project_info (M2) reads project.godot offline — no session required.
"""

from __future__ import annotations

from ..handlers import (
    game_state_probe,
    log_tail,
    node_props,
    project_info,
    scene_tree,
    script_diagnostics,
)
from ..plugins import ToolSpec

_COMPACT = ("compact-10",)
_FULL = ("qa-full",)


def specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="scene_tree",
            presets=_COMPACT + _FULL,
            handler=scene_tree,
            description="Current scene node tree (names, types, paths).",
        ),
        ToolSpec(
            name="node_props",
            presets=_COMPACT + _FULL,
            handler=node_props,
            description="Properties of one node by path.",
        ),
        ToolSpec(
            name="project_info",
            presets=_FULL,
            handler=project_info,
            description="Godot project metadata: version, main scene, autoloads.",
        ),
        ToolSpec(
            name="game_state_probe",
            presets=_COMPACT + _FULL,
            handler=game_state_probe,
            description="Read whitelisted runtime state (variables, counters).",
        ),
        ToolSpec(
            name="script_diagnostics",
            presets=_COMPACT + _FULL,
            handler=script_diagnostics,
            description="GDScript diagnostics for the project (errors/warnings).",
        ),
        ToolSpec(
            name="log_tail",
            presets=_COMPACT + _FULL,
            handler=log_tail,
            description="Tail of the game's stderr/stdout log (Free observation).",
        ),
    ]
