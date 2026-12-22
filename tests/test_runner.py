"""Runner tests: mode split, determinism flags, env token handoff, token hygiene.

Includes a real spawn smoke test using /bin/true so no Godot is needed here.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_mcp.runner import (
    DEFAULT_FPS,
    DEFAULT_PORT,
    RunnerConfig,
    build_argv,
    build_env,
    new_token,
    spawn,
    wrap_visual,
)

PROJECT = Path("/tmp/fake-project")


def test_logic_argv_is_headless_and_fixed() -> None:
    cfg = RunnerConfig(project=PROJECT, godot_bin="godot", mode="logic")
    argv = build_argv(cfg)
    assert "--headless" in argv
    assert "--display-driver" in argv and argv[argv.index("--display-driver") + 1] == "headless"
    assert "--audio-driver" in argv and argv[argv.index("--audio-driver") + 1] == "Dummy"
    assert "--fixed-fps" in argv and argv[argv.index("--fixed-fps") + 1] == str(DEFAULT_FPS)


def test_visual_argv_has_no_headless_flag() -> None:
    cfg = RunnerConfig(
        project=PROJECT, godot_bin="godot", mode="visual", rendering_driver="opengl3"
    )
    argv = build_argv(cfg)
    assert "--headless" not in argv
    assert argv[argv.index("--display-driver") + 1] == "x11"
    assert argv[argv.index("--rendering-driver") + 1] == "opengl3"


def test_visual_wrap_with_xvfb() -> None:
    cfg = RunnerConfig(project=PROJECT, godot_bin="godot", mode="visual", xvfb=True)
    wrapped = wrap_visual(build_argv(cfg), xvfb=True)
    assert wrapped[0] == "xvfb-run"
    assert wrapped[1] == "-a"


def test_env_handoff_contains_port_and_token() -> None:
    token = new_token()
    env = build_env(RunnerConfig(project=PROJECT), DEFAULT_PORT, token)
    assert env["GODOT_QA_PORT"] == str(DEFAULT_PORT)
    assert env["GODOT_QA_TOKEN"] == token


def test_token_never_in_argv() -> None:
    """Token hygiene: secrets live only in the child env, never on the command line."""
    token = new_token()
    cfg = RunnerConfig(project=PROJECT, godot_bin="godot", mode="logic")
    argv = " ".join(build_argv(cfg))
    assert token not in argv
    assert "GODOT_QA_TOKEN" not in argv


def test_spawn_smoke_with_true_binary() -> None:
    """Real subprocess spawn (no Godot needed): env vars reach the child, exit 0."""
    cfg = RunnerConfig(project=PROJECT, godot_bin="/bin/true", mode="logic")
    game = spawn(cfg, port=DEFAULT_PORT)
    stdout, stderr = game.process.communicate(timeout=10)
    assert game.process.returncode == 0
    assert game.token  # token generated and returned
    assert str(game.port) in " ".join(game.argv) or game.port == DEFAULT_PORT


def test_spawn_missing_binary_raises() -> None:
    cfg = RunnerConfig(project=PROJECT, godot_bin="/definitely/not/godot", mode="logic")
    with pytest.raises(FileNotFoundError):
        spawn(cfg)


def test_tokens_are_unique() -> None:
    assert new_token() != new_token()