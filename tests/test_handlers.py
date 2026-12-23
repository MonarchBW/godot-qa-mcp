"""Handler unit tests: PNG variance gate, patch application, M2 checkpoints,
input_sim normalization, project_info parsing.

The pixel-variance check is the M0 screenshot-trap guard: a black/blank frame
must never pass as a valid capture. These tests build tiny PNGs in pure
Python (no imaging deps) and verify the unfiltering + variance math, plus
qa_apply_patch against a temp directory via git apply, M2 file-checkpoint
round-trips (apply -> list -> restore byte-identical), and the offline
project_info parser.
"""

from __future__ import annotations

import asyncio
import struct
import zlib
from pathlib import Path
from typing import Any

from godot_qa_mcp import handlers


def _write_png(path: Path, width: int, height: int, pixels: list[tuple[int, int, int]]) -> None:
    """Minimal 8-bit RGB PNG writer (filter 0 rows), for test fixtures only."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: None
        for x in range(width):
            raw.extend(pixels[y * width + x])
    with path.open("wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", ihdr))
        f.write(chunk(b"IDAT", zlib.compress(bytes(raw))))
        f.write(chunk(b"IEND", b""))


def test_png_variance_uniform_frame_is_zero(tmp_path: Path) -> None:
    p = tmp_path / "uniform.png"
    _write_png(p, 4, 4, [(0x77, 0x77, 0x77)] * 16)
    result = handlers._png_variance(str(p))
    assert result is not None
    width, height, variance = result
    assert (width, height) == (4, 4)
    assert variance == 0.0


def test_png_variance_two_tone_frame_is_positive(tmp_path: Path) -> None:
    p = tmp_path / "two_tone.png"
    _write_png(p, 4, 2, [(0, 0, 0)] * 4 + [(255, 255, 255)] * 4)
    result = handlers._png_variance(str(p))
    assert result is not None
    _, _, variance = result
    assert variance > 0


def test_png_variance_unreadable_file_is_none(tmp_path: Path) -> None:
    p = tmp_path / "junk.png"
    p.write_bytes(b"this is not a png")
    assert handlers._png_variance(str(p)) is None


def test_qa_run_rejects_missing_project() -> None:
    result = asyncio.run(handlers.qa_run({"project": "/definitely/not/here"}))
    assert result["ok"] is False
    assert "project" in result["error"]


def test_qa_run_rejects_bad_mode() -> None:
    result = asyncio.run(
        handlers.qa_run({"project": str(Path(__file__).parent), "mode": "turbo"})
    )
    assert result["ok"] is False
    assert "mode" in result["error"]


def test_qa_apply_patch_applies_txt_diff(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("line one\nline two\n")
    diff = (
        "--- a/notes.txt\n"
        "+++ b/notes.txt\n"
        "@@ -1,2 +1,2 @@\n"
        " line one\n"
        "-line two\n"
        "+line two (patched)\n"
    )
    result: dict[str, Any] = asyncio.run(
        handlers.qa_apply_patch({"project": str(tmp_path), "diff": diff})
    )
    assert result["ok"] is True
    assert result["applied"] is True
    assert "notes.txt" in result["files"]
    assert (tmp_path / "notes.txt").read_text() == "line one\nline two (patched)\n"


def test_qa_apply_patch_rejects_non_applying_diff(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("original\n")
    diff = (
        "--- a/notes.txt\n"
        "+++ b/notes.txt\n"
        "@@ -1 +1 @@\n"
        "-this line does not exist\n"
        "+whatever\n"
    )
    result = asyncio.run(
        handlers.qa_apply_patch({"project": str(tmp_path), "diff": diff})
    )
    assert result["ok"] is False
    assert "patch does not apply" in result["error"]


def test_qa_apply_patch_requires_diff(tmp_path: Path) -> None:
    result = asyncio.run(handlers.qa_apply_patch({"project": str(tmp_path), "diff": ""}))
    assert result["ok"] is False
    assert "diff" in result["error"]


# --- M2: input_sim event normalization --------------------------------------


def test_input_sim_normalizes_key_and_mouse_events() -> None:
    events = [
        {"kind": "key", "keycode": 65, "pressed": True, "tick_offset": 2},
        {"kind": "mouse_button", "button_index": 1},
        {"kind": "mouse_motion", "position": [10, 20]},
    ]
    result = handlers._normalize_input_events(events)
    assert isinstance(result, list)
    assert result[0] == {"kind": "key", "keycode": 65, "pressed": True, "tick_offset": 2}
    assert result[1] == {"kind": "mouse_button", "button_index": 1, "pressed": True}
    assert result[2] == {"kind": "mouse_motion", "position": [10.0, 20.0]}


def test_input_sim_normalization_rejects_bad_kind() -> None:
    result = handlers._normalize_input_events([{"kind": "teleport"}])
    assert isinstance(result, str)
    assert "unsupported kind" in result


def test_input_sim_normalization_lists_touch_kinds_in_error() -> None:
    result = handlers._normalize_input_events([{"kind": "teleport"}])
    assert isinstance(result, str)
    for kind in ("touch_start", "touch_end", "touch_drag"):
        assert kind in result


def test_input_sim_normalizes_touch_events() -> None:
    events = [
        {"kind": "touch_start", "index": 1, "position": [10, 20]},
        {"kind": "touch_end"},
        {"kind": "touch_drag", "index": 0, "position": [30, 40], "tick_offset": 3},
    ]
    result = handlers._normalize_input_events(events)
    assert isinstance(result, list)
    assert result[0] == {"kind": "touch_start", "index": 1, "position": [10.0, 20.0]}
    assert result[1] == {"kind": "touch_end", "index": 0, "position": [0.0, 0.0]}
    assert result[2] == {
        "kind": "touch_drag",
        "index": 0,
        "position": [30.0, 40.0],
        "tick_offset": 3,
    }


def test_input_sim_touch_rejects_bad_position() -> None:
    for kind in ("touch_start", "touch_end", "touch_drag"):
        result = handlers._normalize_input_events([{"kind": kind, "position": 5}])
        assert isinstance(result, str)
        assert f"({kind}) needs position" in result


def test_input_sim_normalization_rejects_empty_list() -> None:
    result = handlers._normalize_input_events([])
    assert isinstance(result, str)
    assert "non-empty" in result


def test_input_sim_requires_live_session() -> None:
    handlers._session = None  # isolate global session state

    async def go() -> dict[str, Any]:
        return await handlers.input_sim({"events": [{"kind": "key", "keycode": 65}]})

    result = asyncio.run(go())
    assert result["ok"] is False
    assert "qa_run" in result["error"]


# --- M2: project_info --------------------------------------------------------


_DEMO_PROJECT_GODOT = """config_version=5

[application]

config/name="fixture game"
run/main_scene="res://scenes/main.tscn"
config/features=PackedStringArray("4.7", "GL Compatibility")

[autoload]

QAHarness="*res://qa_harness/harness.gd"
"""


def test_project_info_parses_godot_project(tmp_path: Path) -> None:
    (tmp_path / "project.godot").write_text(_DEMO_PROJECT_GODOT)
    result: dict[str, Any] = asyncio.run(handlers.project_info({"project": str(tmp_path)}))
    assert result["ok"] is True
    assert result["name"] == "fixture game"
    assert result["main_scene"] == "res://scenes/main.tscn"
    assert result["features"] == ["4.7", "GL Compatibility"]
    assert result["autoloads"] == {"QAHarness": "res://qa_harness/harness.gd"}
    assert result["config_version"] == "5"


def test_project_info_missing_file_errors(tmp_path: Path) -> None:
    result = asyncio.run(handlers.project_info({"project": str(tmp_path)}))
    assert result["ok"] is False
    assert "project.godot" in result["error"]


def test_project_info_missing_project_errors() -> None:
    result = asyncio.run(handlers.project_info({"project": "/definitely/not/here"}))
    assert result["ok"] is False
    assert "project" in result["error"]


# --- M2: file-based checkpoints ----------------------------------------------


_TXT_DIFF = (
    "--- a/notes.txt\n"
    "+++ b/notes.txt\n"
    "@@ -1,2 +1,2 @@\n"
    " line one\n"
    "-line two\n"
    "+line two (patched)\n"
)


def test_checkpoint_round_trip_undoes_patch(tmp_path: Path) -> None:
    notes = tmp_path / "notes.txt"
    original = "line one\nline two\n"
    notes.write_text(original)

    applied: dict[str, Any] = asyncio.run(
        handlers.qa_apply_patch({"project": str(tmp_path), "diff": _TXT_DIFF})
    )
    assert applied["ok"] is True
    ckpt = applied["checkpoint"]
    assert isinstance(ckpt, str) and ckpt
    assert notes.read_text() == "line one\nline two (patched)\n"

    listing: dict[str, Any] = asyncio.run(handlers.checkpoint_list({"project": str(tmp_path)}))
    assert listing["ok"] is True
    assert listing["count"] == 1
    assert listing["checkpoints"][0]["id"] == ckpt
    assert listing["checkpoints"][0]["files"] == [{"path": "notes.txt", "existed": True}]

    restored: dict[str, Any] = asyncio.run(
        handlers.restore({"project": str(tmp_path), "checkpoint_id": ckpt})
    )
    assert restored["ok"] is True
    assert restored["restored"] == ["notes.txt"]
    assert notes.read_text() == original  # byte-identical pre-patch state


def test_failed_patch_leaves_no_checkpoint(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("original\n")
    bad_diff = (
        "--- a/notes.txt\n"
        "+++ b/notes.txt\n"
        "@@ -1 +1 @@\n"
        "-this line does not exist\n"
        "+whatever\n"
    )
    applied = asyncio.run(
        handlers.qa_apply_patch({"project": str(tmp_path), "diff": bad_diff})
    )
    assert applied["ok"] is False

    listing = asyncio.run(handlers.checkpoint_list({"project": str(tmp_path)}))
    assert listing["count"] == 0  # failed patch must not leave a checkpoint


def test_checkpoint_list_empty_for_fresh_project(tmp_path: Path) -> None:
    listing = asyncio.run(handlers.checkpoint_list({"project": str(tmp_path)}))
    assert listing["ok"] is True
    assert listing["count"] == 0


def test_restore_unknown_checkpoint_errors(tmp_path: Path) -> None:
    result = asyncio.run(
        handlers.restore({"project": str(tmp_path), "checkpoint_id": "deadbeef"})
    )
    assert result["ok"] is False
    assert "unknown checkpoint" in result["error"]