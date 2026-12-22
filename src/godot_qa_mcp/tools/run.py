"""Run tools: qa_run (logic/visual), qa_capture, input_sim.

qa_run boots the game under test via runner.py (env token handoff, --fixed-fps
determinism). qa_capture is visual-mode only (render-tick-synced grab).
Handlers land M1/M2.
"""

from __future__ import annotations

from ..plugins import ToolSpec


def specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="qa_run",
            presets=("core-3", "compact-10", "qa-full"),
            description="Boot the game (logic or visual mode); return exit state + log tail.",
        ),
        ToolSpec(
            name="qa_capture",
            presets=("core-3", "compact-10", "qa-full"),
            description="Capture one frame (visual mode only; render-tick-synced).",
        ),
        ToolSpec(
            name="input_sim",
            presets=("compact-10", "qa-full"),
            description="Inject keyboard/mouse/gamepad input on physics-frame ticks.",
        ),
    ]