"""local_profiles tests: one-click MCP client configs for local models.

Guards the onboarding wedge: emitted configs are valid JSON, carry the
selected preset through GODOT_QA_PRESET, and the CLI --emit-config path
works end-to-end (including the unknown-client error). No network, no I/O.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from godot_qa_mcp.local_profiles import cline_config, opencode_config, render, tiny_model_hint
from godot_qa_mcp.server import main


def test_opencode_config_shape() -> None:
    config = opencode_config("core-3")
    entry: dict[str, Any] = config["mcp"]["godot-qa"]
    assert entry["type"] == "local"
    assert entry["command"] == ["godot-qa-mcp"]
    assert entry["environment"]["GODOT_QA_PRESET"] == "core-3"
    assert entry["enabled"] is True


def test_cline_config_shape() -> None:
    config = cline_config("compact-10")
    entry: dict[str, Any] = config["mcpServers"]["godot-qa"]
    assert entry["command"] == "godot-qa-mcp"
    assert entry["args"] == []
    assert entry["environment"]["GODOT_QA_PRESET"] == "compact-10"


def test_render_round_trips_through_json() -> None:
    for client in ("opencode", "cline"):
        text = render(client, "core-3")
        parsed: dict[str, Any] = json.loads(text)
        assert parsed  # valid, non-empty JSON


def test_render_unknown_client_raises() -> None:
    with pytest.raises(ValueError, match="unknown client"):
        render("cursor", "compact-10")


def test_tiny_model_hint_mentions_core_3() -> None:
    hint = tiny_model_hint()
    assert "core-3" in hint
    assert "qa_run" in hint


def test_cli_emit_config_prints_json(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--emit-config", "opencode"])
    assert code == 0
    out = capsys.readouterr().out
    parsed: dict[str, Any] = json.loads(out)
    assert "mcp" in parsed


def test_cli_emit_config_unknown_client_exits_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["--emit-config", "windsurf"])
    assert code == 2
    captured = capsys.readouterr()
    assert "unknown client" in captured.err


def test_cli_emit_config_honors_preset_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GODOT_QA_PRESET", "core-3")
    code = main(["--emit-config", "cline"])
    assert code == 0
    parsed: dict[str, Any] = json.loads(capsys.readouterr().out)
    entry: dict[str, Any] = parsed["mcpServers"]["godot-qa"]
    assert entry["environment"]["GODOT_QA_PRESET"] == "core-3"
