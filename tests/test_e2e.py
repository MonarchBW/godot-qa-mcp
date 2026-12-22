"""M1 exit criterion (plan §7): AI calls qa_run + scene_tree on the demo
WITHOUT an editor open; the harness reads its token via OS.get_environment.

Skipped automatically when no Godot binary is available (CI installs it in
the logic-smoke job; locally it lives at ~/.local/bin/godot).
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from godot_qa_mcp import handlers

REPO = Path(__file__).resolve().parents[1]
DEMO = REPO / "demo"


def _godot_bin() -> str | None:
    env = os.environ.get("GODOT_BIN")
    if env and Path(env).exists():
        return env
    found = shutil.which("godot")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "godot"
    if local.exists():
        return str(local)
    return None


pytestmark = pytest.mark.skipif(_godot_bin() is None, reason="godot binary not available")


def test_qa_run_logic_then_scene_tree_on_demo() -> None:
    bin_ = _godot_bin()
    assert bin_ is not None

    async def go() -> dict[str, Any]:
        run_result = await handlers.qa_run(
            {
                "project": str(DEMO),
                "mode": "logic",
                "timeout_seconds": 45.0,
                "godot_bin": bin_,
            }
        )
        if not run_result.get("ok"):
            return {"run": run_result, "tree": {}}
        try:
            tree = await handlers.scene_tree({})
        finally:
            await handlers._stop_session()
        return {"run": run_result, "tree": tree}

    result = asyncio.run(go())
    assert result["run"]["ok"] is True, result
    assert result["run"]["mode"] == "logic"
    assert result["run"]["status"] == "running"

    tree = result["tree"]
    assert tree["ok"] is True, tree
    assert tree["count"] >= 2  # Main + WhiteRect
    nodes: list[dict[str, Any]] = tree["nodes"]
    names = {node["name"] for node in nodes}
    assert "Main" in names
    assert "WhiteRect" in names


def test_log_tail_shows_demo_boot_line() -> None:
    bin_ = _godot_bin()
    assert bin_ is not None

    async def go() -> dict[str, Any]:
        run_result = await handlers.qa_run(
            {
                "project": str(DEMO),
                "mode": "logic",
                "timeout_seconds": 45.0,
                "godot_bin": bin_,
            }
        )
        if not run_result.get("ok"):
            return {"run": run_result, "tail": {}}
        try:
            tail = await handlers.log_tail({"lines": 50})
        finally:
            await handlers._stop_session()
        return {"run": run_result, "tail": tail}

    result = asyncio.run(go())
    assert result["run"]["ok"] is True, result
    tail = result["tail"]
    assert tail["ok"] is True, tail
    joined = "\n".join(tail["lines"])
    assert "demo main scene ready" in joined