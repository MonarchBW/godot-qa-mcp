"""One-click client configs for local models (the wedge doc's companion).

Emits MCP client configs that wire `godot-qa-mcp` into OpenCode, Cline, or a
raw stdio client — with preset selection for tiny-context local models. Pure
functions; no I/O, fully testable.
"""

from __future__ import annotations

import json
from typing import Any

_COMMAND: list[str] = ["godot-qa-mcp"]


def opencode_config(preset: str = "compact-10") -> dict[str, Any]:
    """OpenCode mcp section snippet (opencode.json)."""
    return {
        "mcp": {
            "godot-qa": {
                "type": "local",
                "command": [*_COMMAND],
                "environment": {"GODOT_QA_PRESET": preset},
                "enabled": True,
            }
        }
    }


def cline_config(preset: str = "compact-10") -> dict[str, Any]:
    """Cline mcp_settings.json snippet."""
    return {
        "mcpServers": {
            "godot-qa": {
                "command": _COMMAND[0],
                "args": [],
                "environment": {"GODOT_QA_PRESET": preset},
            }
        }
    }


def tiny_model_hint() -> str:
    """Guidance for <=14B-context local models: use core-3, nothing more."""
    return (
        "For local models with small contexts (<=14B class), set "
        "GODOT_QA_PRESET=core-3. Three tools beat fifty: qa_run, qa_capture, "
        "qa_apply_patch. Pair with @coding-solo/godot-mcp only if you need "
        "heavy scene authoring."
    )


def render(client: str, preset: str = "compact-10") -> str:
    """Render a client config as JSON text (client: 'opencode' | 'cline')."""
    if client == "opencode":
        return json.dumps(opencode_config(preset), indent=2)
    if client == "cline":
        return json.dumps(cline_config(preset), indent=2)
    raise ValueError(f"unknown client {client!r}; known: opencode, cline")