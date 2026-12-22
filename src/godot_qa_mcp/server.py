"""MCP stdio server entry: tool registry, preset gating, Pro drop-in hook.

M0 status: the registry + preset gating + entry-point discovery are real and
tested. Free tool handlers land in M1 (declared, handler=None until then);
Pro tools arrive via installed entry points — never as stubs in this repo.
"""

from __future__ import annotations

import os

from .plugins import ToolRegistry, ToolSpec, discover_plugins
from .presets import DEFAULT_PRESET, PRESETS, preset_names
from .tools import core_specs


def build_registry(preset: str = DEFAULT_PRESET) -> ToolRegistry:
    """Assemble the tool registry: Free core + discovered Pro plugins.

    Registration raises on duplicates, so a Pro package can never silently
    shadow a core tool.
    """
    registry = ToolRegistry()
    for spec in core_specs():
        registry.register(spec)
    for spec in discover_plugins():
        registry.register(spec)
    # Sanity: every name in the active preset must exist (core or Pro).
    for name in preset_names(preset):
        if registry.get(name) is None:
            raise RuntimeError(
                f"preset {preset!r} requires tool {name!r} which is not registered "
                f"(install godot-qa-mcp-pro for Pro tools)"
            )
    return registry


def active_specs(registry: ToolRegistry, preset: str = DEFAULT_PRESET) -> list[ToolSpec]:
    """Specs visible in the active preset, in stable order."""
    allowed = set(preset_names(preset))
    return sorted(
        (t for t in registry.all() if t.name in allowed),
        key=lambda t: t.name,
    )


def preset_from_env() -> str:
    """GODOT_QA_PRESET selects the tool surface (core-3 for tiny local models)."""
    value = os.environ.get("GODOT_QA_PRESET", DEFAULT_PRESET)
    if value not in PRESETS:
        raise KeyError(f"unknown GODOT_QA_PRESET {value!r}; known: {sorted(PRESETS)}")
    return value


def main() -> int:
    """Console-script entry. MCP wiring lands in M1; M0 exits cleanly."""
    preset = preset_from_env()
    registry = build_registry(preset)
    # M1: FastMCP(stdio) exposing active_specs(registry, preset) + bridge loop.
    raise SystemExit(
        f"M0 scaffold: registry built ({len(registry.names())} tools, preset={preset}). "
        "MCP stdio wiring lands in M1."
    )


def tool_names(preset: str = DEFAULT_PRESET) -> list[str]:
    return [t.name for t in active_specs(build_registry(preset), preset)]