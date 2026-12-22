"""M1 exit criterion (plan §7): AI calls qa_run + scene_tree on the demo
WITHOUT an editor open; the harness reads its token via OS.get_environment.

M2 exit gate: record/replay determinism — record three input events in run 1,
replay the recorded script in a fresh run 2, and assert the dispatched event
SIGNATURE (kinds/keycodes/button_index/pressed/position) matches across runs.
Absolute tick offsets differ per run (different _record_base) and are NOT
compared; the tick-exact contract is same events, same inter-event spacing.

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

# The three events recorded/replayed by the determinism gate.
_DETERMINISM_SCRIPT: list[dict[str, Any]] = [
    {"kind": "key", "keycode": 65, "pressed": True},
    {"kind": "key", "keycode": 65, "pressed": False},
    {"kind": "mouse_button", "button_index": 1, "pressed": True},
]


def _event_signature(events: list[Any]) -> list[tuple[Any, ...]]:
    """Determinism contract: kinds/keycodes/buttons/pressed/positions only.

    tick_offset values are intentionally excluded — they are relative to each
    run's _record_base and differ between runs by design.
    """
    sig: list[tuple[Any, ...]] = []
    for e in events:
        if not isinstance(e, dict):
            continue
        sig.append(
            (
                e.get("kind"),
                e.get("keycode"),
                e.get("button_index"),
                e.get("pressed"),
                tuple(e.get("position", ())),
            )
        )
    return sig


async def _record_events(bin_: str) -> list[Any]:
    """Boot demo, start recording, inject events via input_sim, stop, return script."""
    run_result = await handlers.qa_run(
        {
            "project": str(DEMO),
            "mode": "logic",
            "timeout_seconds": 45.0,
            "godot_bin": bin_,
        }
    )
    assert run_result.get("ok") is True, run_result
    session = handlers.current_session()
    assert session is not None
    try:
        start = await handlers._probe_guarded(session, "input_replay", {"op": "start"})
        assert start.get("ok") is True, start
        sim = await handlers.input_sim({"events": _DETERMINISM_SCRIPT})
        assert sim.get("ok") is True, sim
        await asyncio.sleep(1.0)  # let all queued ticks dispatch
        stop = await handlers._probe_guarded(session, "input_replay", {"op": "stop"})
        assert stop.get("ok") is True, stop
        events: list[Any] = stop.get("events", [])
        assert len(events) == len(_DETERMINISM_SCRIPT), stop
        return events
    finally:
        await handlers._stop_session()


async def _replay_events(bin_: str, script: list[Any]) -> list[Any]:
    """Boot a fresh demo, replay the recorded script, return re-recorded events."""
    run_result = await handlers.qa_run(
        {
            "project": str(DEMO),
            "mode": "logic",
            "timeout_seconds": 45.0,
            "godot_bin": bin_,
        }
    )
    assert run_result.get("ok") is True, run_result
    session = handlers.current_session()
    assert session is not None
    try:
        start = await handlers._probe_guarded(session, "input_replay", {"op": "start"})
        assert start.get("ok") is True, start
        replay = await handlers._probe_guarded(
            session, "input_replay", {"op": "replay", "script": script}
        )
        assert replay.get("ok") is True, replay
        await asyncio.sleep(1.0)  # let all replayed ticks dispatch
        stop = await handlers._probe_guarded(session, "input_replay", {"op": "stop"})
        assert stop.get("ok") is True, stop
        events: list[Any] = stop.get("events", [])
        assert len(events) == len(script), stop
        return events
    finally:
        await handlers._stop_session()


def test_record_replay_is_deterministic_across_two_runs() -> None:
    """M2 hard exit gate: two-run hash check on the event signature."""
    bin_ = _godot_bin()
    assert bin_ is not None

    async def go() -> tuple[list[Any], list[Any]]:
        recorded = await _record_events(bin_)
        replayed = await _replay_events(bin_, recorded)
        return recorded, replayed

    recorded, replayed = asyncio.run(go())
    sig1 = _event_signature(recorded)
    sig2 = _event_signature(replayed)
    assert sig1 == sig2, f"record/replay mismatch:\nrun1={sig1}\nrun2={sig2}"
    assert len(sig1) == 3
    # Sanity: the signature really reflects the injected script.
    assert sig1[0] == ("key", 65, None, True, ())
    assert sig1[2] == ("mouse_button", None, 1, True, ())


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