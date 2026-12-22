"""Game process runner: logic vs visual modes, deterministic flags, env token handoff.

Two modes (the --headless screenshot trap, fixed):
- ``logic``  — true headless, no rendering backend. Fast, CI-friendly. No screenshots.
- ``visual`` — windowed under xvfb (CI) or locally, software renderer selected,
  required for qa_capture / screenshot work.

Token hygiene: GODOT_QA_PORT and GODOT_QA_TOKEN are passed ONLY via the child
process environment. They never appear in argv, never touch disk, never enter
project.godot. The harness reads them with OS.get_environment().
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

RunnerMode = Literal["logic", "visual"]

DEFAULT_PORT = 7420
DEFAULT_FPS = 60


@dataclass(frozen=True)
class RunnerConfig:
    project: Path
    godot_bin: str = "godot"
    mode: RunnerMode = "logic"
    fixed_fps: int = DEFAULT_FPS
    scene: str | None = None  # optional main scene to boot directly
    xvfb: bool = False  # wrap visual mode in xvfb-run -a (CI)
    rendering_driver: str | None = None  # e.g. "opengl3" for software GL under xvfb


def _empty_argv_list() -> list[str]:
    return []


@dataclass
class SpawnedGame:
    process: subprocess.Popen[bytes]
    port: int
    token: str
    argv: list[str] = field(default_factory=_empty_argv_list)


def new_token() -> str:
    return secrets.token_urlsafe(24)


def build_env(config: RunnerConfig, port: int, token: str) -> dict[str, str]:
    """Child environment: inherits os.environ plus QA handoff vars only."""
    env = dict(os.environ)
    env["GODOT_QA_PORT"] = str(port)
    env["GODOT_QA_TOKEN"] = token
    return env


def build_argv(config: RunnerConfig) -> list[str]:
    """Deterministic command line for the game under test (no secrets here)."""
    argv: list[str] = [config.godot_bin, "--path", str(config.project)]
    if config.mode == "logic":
        argv += [
            "--headless",
            "--display-driver", "headless",
            "--audio-driver", "Dummy",
        ]
    else:
        argv += ["--display-driver", "x11"]
        if config.rendering_driver is not None:
            argv += ["--rendering-driver", config.rendering_driver]
    argv += ["--fixed-fps", str(config.fixed_fps)]
    if config.scene is not None:
        argv += [str(config.scene)]
    return argv


def wrap_visual(argv: list[str], xvfb: bool) -> list[str]:
    """Wrap a visual-mode argv in xvfb-run when requested (CI software rendering)."""
    if xvfb:
        return ["xvfb-run", "-a", *argv]
    return argv


def resolve_godot_bin(config: RunnerConfig) -> str:
    """Resolve the Godot binary; raise early with a clear message if missing."""
    candidate = config.godot_bin
    if Path(candidate).exists():
        return candidate
    found = shutil.which(candidate)
    if found is None:
        raise FileNotFoundError(
            f"godot binary not found: {candidate!r}. Set godot_bin in RunnerConfig."
        )
    return found


def spawn(config: RunnerConfig, port: int = DEFAULT_PORT, token: str | None = None) -> SpawnedGame:
    """Spawn the game under test with QA handoff env vars; return the handle.

    ``token`` lets the caller (handlers.qa_run) share one token with the bridge
    server so the hello handshake validates; generated when omitted.
    """
    resolved = RunnerConfig(
        project=config.project,
        godot_bin=resolve_godot_bin(config),
        mode=config.mode,
        fixed_fps=config.fixed_fps,
        scene=config.scene,
        xvfb=config.xvfb,
        rendering_driver=config.rendering_driver,
    )
    token = token if token else new_token()
    argv = wrap_visual(build_argv(resolved), xvfb=resolved.xvfb and resolved.mode == "visual")
    env = build_env(resolved, port, token)
    process = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return SpawnedGame(process=process, port=port, token=token, argv=argv)