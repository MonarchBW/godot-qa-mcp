"""Entry-point plugin discovery.

The MIT core registers its Free tools directly. Pro packages (godot-qa-mcp-pro)
declare their own entry points in the ``godot_qa_mcp.plugins`` group and are
auto-discovered on install. The public repo contains zero Pro stub files.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib.metadata import entry_points
from typing import Any

PLUGIN_GROUP = "godot_qa_mcp.plugins"

ToolHandler = Callable[[dict[str, Any]], Any]


class ToolSpec:
    """A single MCP tool: name, preset membership, and its handler.

    ``input_schema`` is an optional JSON-Schema object ({"type": "object",
    "properties": {...}, "required": [...]}) that the server turns into a real
    typed MCP tool signature — this is how plugin-contributed tools (the Pro
    drop-in) receive arguments. Free tools use typed wrappers in server.py
    instead; the schema field is the generic entry-point mechanism, not a
    Pro stub.
    """

    def __init__(
        self,
        name: str,
        presets: tuple[str, ...],
        handler: ToolHandler | None = None,
        description: str = "",
        input_schema: dict[str, Any] | None = None,
    ) -> None:
        self.name = name
        self.presets = presets
        self.handler = handler
        self.description = description
        self.input_schema = input_schema

    def available_in(self, preset: str) -> bool:
        return preset in self.presets


class ToolRegistry:
    """Ordered collection of tool specs, gated by preset at registration time."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"duplicate tool registration: {spec.name}")
        self._tools[spec.name] = spec

    def names(self) -> list[str]:
        return sorted(self._tools)

    def all(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def in_preset(self, preset: str) -> list[ToolSpec]:
        return sorted(
            (t for t in self._tools.values() if t.available_in(preset)),
            key=lambda t: t.name,
        )


def discover_plugins() -> list[ToolSpec]:
    """Load every tool contributed by installed entry-point plugins.

    Each entry point must resolve to a callable returning a list[ToolSpec].
    Returns [] when no Pro package is installed — the core never depends on it.
    """
    specs: list[ToolSpec] = []
    for ep in entry_points(group=PLUGIN_GROUP):
        factory = ep.load()
        produced: list[ToolSpec] = factory()
        specs.extend(produced)
    return specs