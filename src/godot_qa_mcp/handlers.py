"""Free tool handlers (M1): run, capture, patch, inspect, diagnostics, logs.

Session model: ``qa_run`` boots ONE live game session (bridge + process).
Inspection tools (scene_tree, node_props, game_state_probe, log_tail) query
that live session via bridge Reqs. ``qa_capture`` is one-shot: boot visual,
capture a render-tick-synced frame, stop. ``qa_apply_patch`` is pure file
work plus post-patch diagnostics.

Handlers are async coroutines: MCPServer runs them on the event loop, so
bridge awaits work directly. Blocking subprocess calls (git apply, godot
--check-only) go through ``asyncio.to_thread`` to keep the loop responsive.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from .bridge import BridgeServer, ClientConnection
from .protocol import Req
from .runner import RunnerConfig, RunnerMode, SpawnedGame, new_token, spawn

DEFAULT_HANDSHAKE_TIMEOUT = 30.0
DEFAULT_REQ_TIMEOUT = 10.0
LOG_TAIL_LINES = 200

# Godot error line shapes emitted by --check-only / runtime logs:
#   SCRIPT ERROR: Parse Error: Expected parameter name.
#   at: GDScript::reload (res://bad.gd:2)
_ERR_RE = re.compile(r"(?:SCRIPT |SHADER |)ERROR:\s*(?P<message>.+?)(?:\s*$)")
_AT_RE = re.compile(r"at:\s*\S+\s*\((?P<path>[^)]+):(?P<line>\d+)\)")


def _new_task_list() -> list[asyncio.Task[None]]:
    return []


@dataclass
class Session:
    """One live game-under-test: bridge server + spawned process + log tail."""

    spawned: SpawnedGame
    bridge: BridgeServer
    mode: RunnerMode
    project: Path
    started_at: float = field(default_factory=time.time)
    log_lines: deque[str] = field(default_factory=lambda: deque(maxlen=LOG_TAIL_LINES))
    reader_tasks: list[asyncio.Task[None]] = field(default_factory=_new_task_list)


_session: Session | None = None


def current_session() -> Session | None:
    return _session


def _err(message: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "error": message}
    out.update(extra)
    return out


def _ok(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": True}
    out.update(data)
    return out


def _resolve_project(raw: Any) -> Path | None:
    if raw is None or str(raw).strip() == "":
        return None
    path = Path(str(raw)).expanduser()
    if not path.is_dir():
        return None
    return path.resolve()


def _godot_bin(raw: Any) -> str:
    return str(raw) if raw else os.environ.get("GODOT_BIN", "godot")


def _start_log_readers(session: Session) -> list[asyncio.Task[None]]:
    """Drain the child's stdout/stderr into the log tail (non-blocking)."""
    proc = session.spawned.process

    async def drain(stream: Any, tag: str) -> None:
        if stream is None:
            return
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, stream.readline)
            if not line:
                return
            text = line.decode(errors="replace").rstrip()
            if text:
                session.log_lines.append(f"[{tag}] {text}")

    return [
        asyncio.create_task(drain(proc.stdout, "out")),
        asyncio.create_task(drain(proc.stderr, "err")),
    ]


async def _stop_session() -> None:
    global _session
    session = _session
    if session is None:
        return
    _session = None
    for task in session.reader_tasks:
        task.cancel()
    proc = session.spawned.process
    if proc.poll() is None:
        proc.terminate()
        for _ in range(50):
            if proc.poll() is not None:
                break
            await asyncio.sleep(0.1)
        if proc.poll() is None:
            proc.kill()
    await session.bridge.stop()


def _new_req_id() -> str:
    return uuid.uuid4().hex[:12]


async def _probe(session: Session, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Send one Req to the runtime client and unwrap the Res."""
    req = Req(id=_new_req_id(), tool=tool, args=args)
    res = await session.bridge.send_req("runtime", req, timeout=DEFAULT_REQ_TIMEOUT)
    if not res.ok:
        return _err(str(res.error or "runtime probe failed"), tool=tool)
    raw: Any = res.data
    data: dict[str, Any] = (
        cast("dict[str, Any]", raw) if isinstance(raw, dict) else {"value": raw}
    )
    return _ok(data)


async def _probe_guarded(
    session: Session, tool: str, args: dict[str, Any]
) -> dict[str, Any]:
    """Send a Req; on transport failure the runtime is dead — stop cleanly.

    Prevents orphaned Godot processes and dead-executor errors when a probe
    times out (M1 E2E lesson: an unhandled TimeoutError leaked the session).
    """
    try:
        return await _probe(session, tool, args)
    except (TimeoutError, RuntimeError, OSError) as exc:
        await _stop_session()
        return _err(f"runtime probe failed: {exc}", tool=tool)


# --- qa_run ---------------------------------------------------------------


async def qa_run(args: dict[str, Any]) -> dict[str, Any]:
    """Boot the game under test; keep the session live for inspection tools."""
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    raw_mode = str(args.get("mode", "logic"))
    if raw_mode not in ("logic", "visual"):
        return _err("mode must be 'logic' or 'visual'", mode=raw_mode)
    mode: RunnerMode = "logic" if raw_mode == "logic" else "visual"
    scene = str(args.get("scene") or "") or None
    timeout = float(args.get("timeout_seconds", DEFAULT_HANDSHAKE_TIMEOUT))
    bin_ = _godot_bin(args.get("godot_bin"))

    await _stop_session()

    token = new_token()
    bridge = BridgeServer(port=0, token=token)
    port = await bridge.start()

    xvfb = mode == "visual" and shutil.which("xvfb-run") is not None
    cfg = RunnerConfig(
        project=project,
        godot_bin=bin_,
        mode=mode,
        scene=scene,
        xvfb=xvfb,
        rendering_driver="opengl3" if mode == "visual" else None,
    )
    spawned = spawn(cfg, port=port, token=token)
    session = Session(spawned=spawned, bridge=bridge, mode=mode, project=project)
    global _session
    _session = session
    session.reader_tasks = _start_log_readers(session)

    try:
        conn: ClientConnection = await bridge.wait_for_role("runtime", timeout)
    except TimeoutError:
        tail = list(session.log_lines)
        await _stop_session()
        return _err(
            f"runtime harness did not connect within {timeout}s "
            "(is the qa_harness autoload installed in the project?)",
            log_tail=tail,
        )

    # Initial probe so qa_run returns something useful immediately.
    scene_nodes = 0
    try:
        probe = await _probe(session, "scene_tree", {})
        if probe.get("ok"):
            scene_nodes = int(probe.get("count", 0))
    except Exception:
        pass

    return _ok({
        "status": "running",
        "pid": spawned.process.pid,
        "port": port,
        "mode": mode,
        "project": str(project),
        "role": conn.role,
        "scene_nodes": scene_nodes,
        "log_tail": list(session.log_lines),
    })


# --- qa_capture (one-shot visual) -----------------------------------------


async def qa_capture(args: dict[str, Any]) -> dict[str, Any]:
    """Capture one render-tick-synced frame (visual mode only)."""
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    if shutil.which("xvfb-run") is None and os.environ.get("DISPLAY", "") == "":
        return _err("visual capture needs a display (xvfb-run missing and no DISPLAY)")
    output = str(args.get("output") or "")
    if not output:
        fd, output = tempfile.mkstemp(prefix="godot-qa-capture-", suffix=".png")
        os.close(fd)
    timeout = float(args.get("timeout_seconds", DEFAULT_HANDSHAKE_TIMEOUT))
    bin_ = _godot_bin(args.get("godot_bin"))

    await _stop_session()
    token = new_token()
    bridge = BridgeServer(port=0, token=token)
    port = await bridge.start()
    cfg = RunnerConfig(
        project=project,
        godot_bin=bin_,
        mode="visual",
        xvfb=shutil.which("xvfb-run") is not None,
        rendering_driver="opengl3",
    )
    spawned = spawn(cfg, port=port, token=token)
    session = Session(spawned=spawned, bridge=bridge, mode="visual", project=project)
    global _session
    _session = session
    session.reader_tasks = _start_log_readers(session)

    try:
        await bridge.wait_for_role("runtime", timeout)
    except TimeoutError:
        tail = list(session.log_lines)
        await _stop_session()
        return _err("runtime harness did not connect for capture", log_tail=tail)

    req = Req(id=_new_req_id(), tool="qa_capture", args={"output": output})
    try:
        res = await session.bridge.send_req("runtime", req, timeout=timeout)
    except Exception as exc:
        await _stop_session()
        return _err(f"capture request failed: {exc}")

    if not res.ok:
        await _stop_session()
        return _err(str(res.error or "capture failed"), log_tail=list(session.log_lines))

    raw: Any = res.data
    data: dict[str, Any] = {}
    if isinstance(raw, dict):
        data = cast("dict[str, Any]", raw)
    path = str(data.get("path", output))
    # Verify the frame is real: non-black pixel variance (plan §6 screenshot trap).
    variance = _png_variance(path)
    if variance is None:
        await _stop_session()
        return _err(f"capture produced no readable PNG at {path}")
    width, height, var = variance
    await _stop_session()
    return _ok({
        "path": path,
        "width": width,
        "height": height,
        "variance": round(var, 2),
        "non_black": var > 0,
    })


def _png_variance(path: str) -> tuple[int, int, float] | None:
    """(width, height, variance) for an 8-bit PNG, or None if unreadable."""
    import struct
    import zlib

    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    width = height = bit_depth = color_type = 0
    idat = bytearray()
    while pos + 8 <= len(raw):
        length = struct.unpack(">I", raw[pos:pos + 4])[0]
        ctype = raw[pos + 4:pos + 8]
        data = raw[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", data[:10])
        elif ctype == b"IDAT":
            idat += data
        elif ctype == b"IEND":
            break
        pos += 12 + length
    if bit_depth != 8:
        return None
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    stride = width * channels
    try:
        decomp = zlib.decompress(bytes(idat))
    except zlib.error:
        return None
    if len(decomp) != height * (stride + 1):
        return None

    def paeth(a: int, b: int, c: int) -> int:
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        if pa <= pb and pa <= pc:
            return a
        if pb <= pc:
            return b
        return c

    recon = bytearray(width * height * channels)
    prev = bytearray(stride)
    off = 0
    for y in range(height):
        f = decomp[off]
        off += 1
        row = bytearray(decomp[off:off + stride])
        off += stride
        if f == 1:
            for i in range(channels, stride):
                row[i] = (row[i] + row[i - channels]) & 255
        elif f == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                a = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((a + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = row[i - channels] if i >= channels else 0
                c = prev[i - channels] if i >= channels else 0
                row[i] = (row[i] + paeth(a, prev[i], c)) & 255
        base = y * stride
        recon[base:base + stride] = row
        prev = row

    n = len(recon)
    mean = sum(recon) / n
    variance = sum((v - mean) ** 2 for v in recon) / n
    return width, height, variance


# --- inspection tools (live session) --------------------------------------


def _require_session() -> Session | dict[str, Any]:
    if _session is None:
        return _err("no live session; call qa_run first")
    return _session


async def scene_tree(args: dict[str, Any]) -> dict[str, Any]:
    session = _require_session()
    if isinstance(session, dict):
        return session
    return await _probe_guarded(session, "scene_tree", {})


async def node_props(args: dict[str, Any]) -> dict[str, Any]:
    session = _require_session()
    if isinstance(session, dict):
        return session
    path = str(args.get("path") or "")
    if not path:
        return _err("path is required (node path, e.g. /root/Main)")
    return await _probe_guarded(session, "node_props", {"path": path})


async def game_state_probe(args: dict[str, Any]) -> dict[str, Any]:
    session = _require_session()
    if isinstance(session, dict):
        return session
    keys_raw: Any = args.get("keys") or []
    items: list[Any] = []
    if isinstance(keys_raw, list):
        items = cast("list[Any]", keys_raw)
    elif keys_raw:
        items = [keys_raw]
    keys = [str(item) for item in items if str(item).strip()]
    return await _probe_guarded(session, "game_state_probe", {"keys": keys})


async def log_tail(args: dict[str, Any]) -> dict[str, Any]:
    session = _require_session()
    if isinstance(session, dict):
        return session
    lines = int(args.get("lines", LOG_TAIL_LINES))
    lines = max(1, min(lines, LOG_TAIL_LINES))
    return _ok({"lines": list(session.log_lines)[-lines:], "count": len(session.log_lines)})


# --- script_diagnostics (offline, no session needed) ----------------------


def _collect_gd_files(project: Path, limit: int) -> list[Path]:
    files: list[Path] = []
    for path in sorted(project.rglob("*.gd")):
        parts = set(path.parts)
        if ".godot" in parts:
            continue
        files.append(path)
        if len(files) >= limit:
            break
    return files


def _run_check_only(bin_: str, project: Path, script: Path) -> str:
    """godot --check-only on one script; returns combined output."""
    proc = subprocess.run(
        [
            bin_,
            "--headless",
            "--display-driver", "headless",
            "--audio-driver", "Dummy",
            "--path", str(project),
            "--check-only",
            "--script", str(script.relative_to(project)),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return (proc.stdout or "") + (proc.stderr or "")


def _parse_diagnostics(output: str, project: Path) -> list[dict[str, Any]]:
    diags: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in output.splitlines():
        err = _ERR_RE.search(line)
        at = _AT_RE.search(line)
        if err and not at:
            current = {"message": err.group("message").strip()}
        elif at:
            raw_path = at.group("path")
            rel = raw_path.replace("res://", "")
            current["file"] = rel
            current["line"] = int(at.group("line"))
            current.setdefault("message", "error")
            diags.append(current)
            current = {}
    return diags


async def script_diagnostics(args: dict[str, Any]) -> dict[str, Any]:
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    bin_ = _godot_bin(args.get("godot_bin"))
    limit = int(args.get("max_files", 200))
    files = _collect_gd_files(project, limit)
    if not files:
        return _ok({"diagnostics": [], "files_checked": 0})

    loop = asyncio.get_running_loop()
    diags: list[dict[str, Any]] = []
    checked = 0
    for script in files:
        try:
            output = await loop.run_in_executor(None, _run_check_only, bin_, project, script)
        except (subprocess.TimeoutExpired, OSError) as exc:
            diags.append({"file": str(script), "message": f"check failed: {exc}"})
            continue
        checked += 1
        diags.extend(_parse_diagnostics(output, project))
    return _ok({"diagnostics": diags, "files_checked": checked, "error_count": len(diags)})


# --- qa_apply_patch ---------------------------------------------------------


def _git_apply(project: Path, diff: str) -> tuple[bool, str]:
    """Apply a unified diff via git apply (works outside a repo)."""
    check = subprocess.run(
        ["git", "apply", "--check", "-"],
        input=diff, capture_output=True, text=True, cwd=str(project), timeout=30,
    )
    if check.returncode != 0:
        return False, (check.stderr or check.stdout or "git apply --check failed").strip()
    apply = subprocess.run(
        ["git", "apply", "-"],
        input=diff, capture_output=True, text=True, cwd=str(project), timeout=30,
    )
    if apply.returncode != 0:
        return False, (apply.stderr or apply.stdout or "git apply failed").strip()
    return True, ""


async def qa_apply_patch(args: dict[str, Any]) -> dict[str, Any]:
    """Apply a unified diff, then run GDScript diagnostics on touched files."""
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    diff = str(args.get("diff") or "")
    if not diff.strip():
        return _err("diff is required (unified diff text)")
    bin_ = _godot_bin(args.get("godot_bin"))

    loop = asyncio.get_running_loop()
    applied, err = await loop.run_in_executor(None, _git_apply, project, diff)
    if not applied:
        return _err(f"patch does not apply: {err}")

    # Post-patch diagnostics on files named in the diff (fast path).
    touched = _touched_files(diff)
    diags: list[dict[str, Any]] = []
    for rel in touched:
        script = project / rel
        if not script.exists() or not rel.endswith(".gd"):
            continue
        try:
            output = await loop.run_in_executor(None, _run_check_only, bin_, project, script)
        except (subprocess.TimeoutExpired, OSError) as exc:
            diags.append({"file": rel, "message": f"check failed: {exc}"})
            continue
        diags.extend(_parse_diagnostics(output, project))
    return _ok({"applied": True, "files": touched, "diagnostics": diags})


def _touched_files(diff: str) -> list[str]:
    """Extract b/... paths from a unified diff's --- / +++ / diff headers."""
    paths: list[str] = []
    for line in diff.splitlines():
        for prefix in ("--- ", "+++ "):
            if line.startswith(prefix):
                raw = line[len(prefix):].strip()
                if raw.startswith("b/") or raw.startswith("a/"):
                    rel = raw[2:]
                    if rel not in paths:
                        paths.append(rel)
    return paths