"""Run tools: qa_run (logic/visual), qa_capture, input_sim.

qa_run boots the game under test via runner.py (env token handoff, --fixed-fps
determinism) and keeps one live session for the inspection tools. qa_capture is
visual-mode only (render-tick-synced grab + pixel-variance guard). input_sim
(M2) injects keyboard/mouse input onto physics-frame ticks of the live session.
"""

from __future__ import annotations

from ..handlers import input_sim, qa_capture, qa_run
from ..plugins import ToolSpec


def specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="qa_run",
            presets=("core-3", "compact-10", "qa-full"),
            handler=qa_run,
            description="Boot the game (logic or visual mode); return status + log tail.",
        ),
        ToolSpec(
            name="qa_capture",
            presets=("core-3", "compact-10", "qa-full"),
            handler=qa_capture,
            description="Capture one frame (visual mode only; render-tick-synced).",
        ),
        ToolSpec(
            name="input_sim",
            presets=("compact-10", "qa-full"),
            handler=input_sim,
            description="Inject keyboard/mouse input on physics-frame ticks.",
        ),
    ]
