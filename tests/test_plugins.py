"""Entry-point plugin discovery tests — proves the Pro drop-in path works with
zero Pro code in this repo (the stub-free guarantee)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from godot_qa_mcp import plugins as plugins_mod
from godot_qa_mcp.plugins import ToolRegistry, ToolSpec, discover_plugins


class _FakeEntryPoint:
    def __init__(self, factory: Callable[[], list[ToolSpec]]) -> None:
        self._factory = factory

    def load(self) -> Callable[[], list[ToolSpec]]:
        return self._factory


def _fake_pro_factory() -> list[ToolSpec]:
    """Stand-in for what godot-qa-mcp-pro would register via entry points."""
    return [
        ToolSpec(name="screenshot_diff_engine", presets=("qa-full",), description="pro diff"),
        ToolSpec(name="mobile_touch", presets=("qa-full",), description="pro mobile"),
    ]


def test_discover_plugins_returns_empty_when_no_pro_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        plugins_mod, "entry_points", lambda **kwargs: []  # noqa: ARG005
    )
    assert discover_plugins() == []


def test_discover_plugins_finds_dummy_pro_plugin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        plugins_mod,
        "entry_points",
        lambda **kwargs: [_FakeEntryPoint(_fake_pro_factory)],  # noqa: ARG005
    )
    specs = discover_plugins()
    assert [s.name for s in specs] == ["screenshot_diff_engine", "mobile_touch"]
    assert all(s.available_in("qa-full") for s in specs)


def test_registry_rejects_duplicate_registration() -> None:
    registry = ToolRegistry()
    registry.register(ToolSpec(name="qa_run", presets=("core-3",)))
    with pytest.raises(ValueError, match="duplicate"):
        registry.register(ToolSpec(name="qa_run", presets=("core-3",)))


def test_registry_preset_filtering() -> None:
    registry = ToolRegistry()
    registry.register(ToolSpec(name="qa_run", presets=("core-3", "compact-10")))
    registry.register(ToolSpec(name="mobile_touch", presets=("qa-full",)))
    assert [t.name for t in registry.in_preset("core-3")] == ["qa_run"]
    assert [t.name for t in registry.in_preset("qa-full")] == ["mobile_touch"]


def test_entry_point_group_name() -> None:
    """The group name is the contract Pro packages must declare."""
    assert plugins_mod.PLUGIN_GROUP == "godot_qa_mcp.plugins"


def test_unused_alias() -> None:
    """Keep ToolSpec/ToolRegistry import surface stable."""
    assert ToolSpec is not None
    assert ToolRegistry is not None
    _ = Any  # silence unused import warning in strict mode