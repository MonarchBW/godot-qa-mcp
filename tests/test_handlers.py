"""Handler unit tests: pure-Python PNG variance gate + patch application.

The pixel-variance check is the M0 screenshot-trap guard: a black/blank frame
must never pass as a valid capture. These tests build tiny PNGs in pure
Python (no imaging deps) and verify the unfiltering + variance math, plus
qa_apply_patch against a temp directory via git apply.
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