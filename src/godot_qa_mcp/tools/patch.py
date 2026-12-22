"""Self-correction primitive: qa_apply_patch (core-3).

Applies a unified-diff patch to project files and reports LSP diagnostics
afterwards, so a local model can catch -> patch -> verify in one loop.
Handler lands M1.
"""

from __future__ import annotations

from ..plugins import ToolSpec


def specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="qa_apply_patch",
            presets=("core-3", "compact-10", "qa-full"),
            description="Apply a unified diff to project files; returns post-patch diagnostics.",
        ),
    ]