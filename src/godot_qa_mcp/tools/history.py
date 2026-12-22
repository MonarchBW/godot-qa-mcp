"""History tools: checkpoint_list, restore.

v3 errata: history_diff and the diff engine are PRO — they live in the
godot-qa-mcp-pro wheel via entry points, not here. MIT ships only
checkpoint_list + restore. Handlers land M2.
"""

from __future__ import annotations

from ..plugins import ToolSpec


def specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="checkpoint_list",
            presets=("qa-full",),
            description="List file-state checkpoints taken before patches.",
        ),
        ToolSpec(
            name="restore",
            presets=("compact-10", "qa-full"),
            description="Restore the project to a checkpoint.",
        ),
    ]