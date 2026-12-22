"""History tools: checkpoint_list, restore (M2, file-based).

v3 errata: history_diff and the diff engine are PRO — they live in the
godot-qa-mcp-pro wheel via entry points, not here. MIT ships only
checkpoint_list + restore. M2 guardrail: these are lightweight FILE snapshots
of the project directory (plain files on disk), paired with qa_apply_patch —
never an engine/scene-state snapshot.
"""

from __future__ import annotations

from ..handlers import checkpoint_list, restore
from ..plugins import ToolSpec


def specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="checkpoint_list",
            presets=("qa-full",),
            handler=checkpoint_list,
            description="List file-state checkpoints taken before patches.",
        ),
        ToolSpec(
            name="restore",
            presets=("compact-10", "qa-full"),
            handler=restore,
            description="Restore the project to a file checkpoint (undo a patch).",
        ),
    ]