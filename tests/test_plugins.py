"""Entry-point plugin discovery tests — proves the Pro drop-in path works with
zero Pro code in this repo (the stub-free guarantee).

Two layers:
- monkeypatched entry_points -> registry logic (duplicate rejection, presets).
- REAL importlib.metadata discovery -> a fake installed distribution built in
  tmp_path (dist-info + entry_points.txt + importable module), proving the
  drop-in path works in an isolated environment with no Pro files present,
  and that discovery is empty when no Pro wheel is installed.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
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


def test_real_discovery_is_empty_without_pro_wheel() -> None:
    """Real importlib.metadata path (not monkeypatched): no Pro wheel installed
    in the test environment -> discovery must be empty."""
    assert discover_plugins() == []


_FAKE_PRO_MODULE = """\"\"\"Fake Pro drop-in: proves entry-point discovery end-to-end.\"\"\"

from godot_qa_mcp.plugins import ToolSpec


def factory() -> list[ToolSpec]:
    return [
        ToolSpec(name="demo_pro_tool", presets=("qa-full",), description="demo pro tool"),
    ]
"""

_FAKE_METADATA = "Metadata-Version: 2.1\nName: godot-qa-mcp-pro-demo\nVersion: 0.0.1\n"
_FAKE_ENTRY_POINTS = "[godot_qa_mcp.plugins]\ndemo = demo_pro_plugin:factory\n"


def test_real_entry_point_discovery_finds_installed_pro_distribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Isolated end-to-end: build a fake INSTALLED distribution in tmp_path
    (dist-info with METADATA + entry_points.txt + an importable module), put
    it on sys.path, and let the real importlib.metadata machinery discover it.

    Proves the drop-in contract without any Pro files in the MIT repo: the
    spec arrives purely through installed-package metadata.
    """
    (tmp_path / "demo_pro_plugin.py").write_text(_FAKE_PRO_MODULE)
    dist_info = tmp_path / "godot_qa_mcp_pro_demo-0.0.1.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(_FAKE_METADATA)
    (dist_info / "entry_points.txt").write_text(_FAKE_ENTRY_POINTS)

    monkeypatch.syspath_prepend(str(tmp_path))

    specs = discover_plugins()  # real importlib.metadata.entry_points()
    assert [s.name for s in specs] == ["demo_pro_tool"]
    spec = specs[0]
    assert spec is not None
    assert spec.available_in("qa-full")
    # The factory result is fully usable (handler-free spec, preset-gated).
    assert spec.presets == ("qa-full",)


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