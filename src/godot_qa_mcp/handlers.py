"""Free tool handlers: run, capture, patch, inspect, diagnostics, logs, input,
history, project metadata.

Session model: ``qa_run`` boots ONE live game session (bridge + process).
Inspection tools (scene_tree, node_props, game_state_probe, log_tail) and the
M2 ``input_sim`` query that live session via bridge Reqs. ``qa_capture`` is
one-shot: boot visual, capture a render-tick-synced frame, stop.
``qa_apply_patch`` is file work plus post-patch diagnostics; it snapshots the
files it is about to change so ``restore`` can undo a patch (M2 checkpoints).
``project_info`` reads ``project.godot`` offline; ``checkpoint_list``/``restore``
are file-based snapshots paired with ``qa_apply_patch`` (M2 guardrail: never a
scene-tree or engine-state snapshot — plain files on disk).

Handlers are async coroutines: MCPServer runs them on the event loop, so
bridge awaits work directly. Blocking subprocess calls (git apply, godot
--check-only) go through ``asyncio.to_thread`` to keep the loop responsive.
"""

from __future__ import annotations

import asyncio
import configparser
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from .bridge import BridgeServer, ClientConnection
from .protocol import Req
from .runner import RunnerConfig, RunnerMode, SpawnedGame, new_token, spawn

DEFAULT_HANDSHAKE_TIMEOUT = 30.0
DEFAULT_REQ_TIMEOUT = 10.0
LOG_TAIL_LINES = 200

# M2 file-based checkpoints (guardrail: lightweight file snapshots paired with
# qa_apply_patch — never an engine/scene-state snapshot). Override the store
# location with GODOT_QA_CHECKPOINT_DIR; default lives beside the project.
CHECKPOINT_DIR_ENV = "GODOT_QA_CHECKPOINT_DIR"
CHECKPOINT_SUBDIR = ".godot-qa"
CHECKPOINT_DIRNAME = "checkpoints"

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


async def probe_runtime(session: Session, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Public guarded runtime probe — the bridge entry point for plugin engines.

    Plugin engines (e.g. the Pro stress_input engine) drive the harness
    through this instead of the private _probe_guarded: on transport failure
    the session is stopped cleanly and an error dict is returned.
    """
    return await _probe_guarded(session, tool, args)


async def stop_session() -> None:
    """Public session shutdown — cleanup entry point for plugin engines.

    Idempotent and safe on an already-dead process; plugin engines call this
    after detecting a crash so log readers and the bridge are torn down.
    """
    await _stop_session()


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
    """Apply a unified diff, snapshot touched files, then run GDScript diagnostics.

    M2: BEFORE applying, the pre-patch contents of every touched file are
    snapshotted into a file-based checkpoint so ``restore`` can undo the patch.
    Checkpoint failure is non-fatal — the patch still applies and reports
    ``checkpoint: null``. If the patch itself fails to apply, the checkpoint is
    discarded (nothing to undo).
    """
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    diff = str(args.get("diff") or "")
    if not diff.strip():
        return _err("diff is required (unified diff text)")
    bin_ = _godot_bin(args.get("godot_bin"))

    loop = asyncio.get_running_loop()
    touched = _touched_files(diff)

    # Snapshot pre-patch contents FIRST so restore can undo this patch (M2).
    checkpoint_id: str | None = None
    checkpoint_error: str | None = None
    try:
        meta = await loop.run_in_executor(None, _create_checkpoint, project, touched)
        checkpoint_id = str(meta["id"])
    except OSError as exc:
        checkpoint_error = f"checkpoint snapshot failed: {exc}"

    applied, err = await loop.run_in_executor(None, _git_apply, project, diff)
    if not applied:
        # Patch failed: nothing changed, drop the checkpoint we made.
        if checkpoint_id is not None:
            await loop.run_in_executor(
                None, shutil.rmtree, _checkpoint_root(project) / checkpoint_id, True
            )
        return _err(f"patch does not apply: {err}")

    # Post-patch diagnostics on files named in the diff (fast path).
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
    result = _ok({"applied": True, "files": touched, "diagnostics": diags})
    result["checkpoint"] = checkpoint_id
    if checkpoint_error is not None:
        result["checkpoint_error"] = checkpoint_error
    return result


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


# --- M2 file-based checkpoints (guardrail: plain files on disk) ------------


def _checkpoint_root(project: Path) -> Path:
    """Directory holding this project's checkpoints (env-overridable)."""
    raw = os.environ.get(CHECKPOINT_DIR_ENV, "")
    if raw.strip():
        return Path(raw).expanduser()
    return project / CHECKPOINT_SUBDIR / CHECKPOINT_DIRNAME


def _snapshot_files(project: Path, rel_paths: list[str], ckpt_dir: Path) -> list[dict[str, Any]]:
    """Copy pre-patch contents of rel_paths into ckpt_dir/files, keeping layout.

    Records whether each file existed before the patch so restore can recreate
    deleted files and remove files the patch newly created.
    """
    entries: list[dict[str, Any]] = []
    for rel in rel_paths:
        src = project / rel
        existed = src.is_file()
        if existed:
            dst = ckpt_dir / "files" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        entries.append({"path": rel, "existed": existed})
    return entries


def _create_checkpoint(project: Path, rel_paths: list[str]) -> dict[str, Any]:
    """Snapshot the given files into a new checkpoint; returns its metadata."""
    ckpt_id = uuid.uuid4().hex[:12]
    ckpt_dir = _checkpoint_root(project) / ckpt_id
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    entries = _snapshot_files(project, rel_paths, ckpt_dir)
    created = time.time()
    meta: dict[str, Any] = {
        "id": ckpt_id,
        "created_at": created,
        "created_iso": datetime.fromtimestamp(created).isoformat(),
        "project": str(project),
        "files": entries,
    }
    (ckpt_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def _load_checkpoint(project: Path, ckpt_id: str) -> dict[str, Any] | None:
    meta_path = _checkpoint_root(project) / ckpt_id / "meta.json"
    if not meta_path.is_file():
        return None
    try:
        raw: Any = json.loads(meta_path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(raw, dict):
        return None
    return cast("dict[str, Any]", raw)


async def checkpoint_list(args: dict[str, Any]) -> dict[str, Any]:
    """List file-state checkpoints taken before patches (newest first)."""
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    root = _checkpoint_root(project)
    metas: list[dict[str, Any]] = []
    if root.is_dir():
        for sub in sorted(root.iterdir()):
            meta = _load_checkpoint(project, sub.name)
            if meta is not None:
                metas.append(meta)
    metas.sort(key=lambda m: float(m.get("created_at", 0.0)), reverse=True)
    return _ok({"checkpoints": metas, "count": len(metas)})


async def restore(args: dict[str, Any]) -> dict[str, Any]:
    """Restore the project to a checkpoint (undo the patch that created it)."""
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    ckpt_id = str(args.get("checkpoint_id") or "")
    if not ckpt_id:
        return _err("checkpoint_id is required")
    meta = _load_checkpoint(project, ckpt_id)
    if meta is None:
        return _err(f"unknown checkpoint {ckpt_id!r}", checkpoint_id=ckpt_id)

    ckpt_dir = _checkpoint_root(project) / ckpt_id
    files_raw: Any = meta.get("files", [])
    items: list[Any] = cast("list[Any]", files_raw) if isinstance(files_raw, list) else []
    restored: list[str] = []
    removed: list[str] = []
    loop = asyncio.get_running_loop()

    def _restore_one(entry: Any) -> tuple[str, bool]:
        if not isinstance(entry, dict):
            return ("", False)
        ev = cast("dict[str, Any]", entry)
        rel = str(ev.get("path", ""))
        if not rel:
            return ("", False)
        target = project / rel
        if ev.get("existed"):
            src = ckpt_dir / "files" / rel
            if src.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                return (rel, True)
            return (rel, False)
        # File did not exist before the patch -> it was created by the patch.
        if target.exists():
            target.unlink()
            return (rel, True)
        return (rel, False)

    for entry in items:
        rel, did = await loop.run_in_executor(None, _restore_one, entry)
        if not did or not rel:
            continue
        entry_existed = isinstance(entry, dict) and bool(
            cast("dict[str, Any]", entry).get("existed")
        )
        if entry_existed:
            restored.append(rel)
        else:
            removed.append(rel)
    return _ok({"restored": restored, "removed": removed, "checkpoint_id": ckpt_id})


# --- M2 input_sim (live session, frame-tick injection) ---------------------


def _norm_position(raw: Any, i: int, kind: str) -> list[float] | str:
    """Normalize a [x, y] position pair; returns list or an error string."""
    if not isinstance(raw, list):
        return f"event at index {i} ({kind}) needs position [x, y]"
    vals = cast("list[Any]", raw)
    if len(vals) < 2:
        return f"event at index {i} ({kind}) needs position [x, y]"
    return [float(vals[0]), float(vals[1])]


def _normalize_input_events(raw: Any) -> list[dict[str, Any]] | str:
    """Validate + normalize input event dicts; returns list or an error string."""
    if not isinstance(raw, list):
        return "events must be a list of input event objects"
    items = cast("list[Any]", raw)
    if not items:
        return "events must be a non-empty list"
    out: list[dict[str, Any]] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            return f"event at index {i} is not an object"
        ev = cast("dict[str, Any]", item)
        kind = str(ev.get("kind", ""))
        clean: dict[str, Any] = {"kind": kind}
        if kind == "key":
            clean["keycode"] = int(ev.get("keycode", 0))
            clean["pressed"] = bool(ev.get("pressed", True))
        elif kind == "mouse_button":
            clean["button_index"] = int(ev.get("button_index", 1))
            clean["pressed"] = bool(ev.get("pressed", True))
        elif kind == "mouse_motion":
            pos = _norm_position(ev.get("position", [0.0, 0.0]), i, kind)
            if isinstance(pos, str):
                return pos
            clean["position"] = pos
        elif kind in ("touch_start", "touch_end", "touch_drag"):
            clean["index"] = int(ev.get("index", 0))
            pos = _norm_position(ev.get("position", [0.0, 0.0]), i, kind)
            if isinstance(pos, str):
                return pos
            clean["position"] = pos
        else:
            return (
                f"event at index {i} has unsupported kind {kind!r}"
                " (key|mouse_button|mouse_motion|touch_start|touch_end|touch_drag)"
            )
        if "tick_offset" in ev:
            clean["tick_offset"] = int(ev["tick_offset"])
        out.append(clean)
    return out


async def input_sim(args: dict[str, Any]) -> dict[str, Any]:
    """Inject keyboard/mouse/touch input onto physics-frame ticks of the live session.

    Events are queued frame-indexed and dispatched at the top of the harness's
    _physics_process (never Input.parse_input_event on WS arrival). Optional
    per-event ``tick_offset`` spaces them across ticks; optional ``tick`` sets
    the base tick. Touch kinds (touch_start/touch_end/touch_drag) carry an
    ``index`` (finger id) and ``position`` — the mobile suite drives them via
    the same tick queue as key/mouse.
    """
    session = _require_session()
    if isinstance(session, dict):
        return session
    normalized = _normalize_input_events(args.get("events"))
    if isinstance(normalized, str):
        return _err(normalized)
    probe_args: dict[str, Any] = {"events": normalized}
    if "tick" in args:
        probe_args["tick"] = int(args["tick"])
    return await _probe_guarded(session, "input_sim", probe_args)


# --- M2 project_info (offline project.godot metadata) ----------------------


def _unquote(value: str) -> str:
    """Strip one layer of surrounding double quotes from a Godot INI value."""
    value = value.strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        return value[1:-1]
    return value


def _parse_project_godot(project: Path) -> dict[str, Any]:
    """Read config/name, main scene, autoloads, and features from project.godot.

    Godot 4 puts ``config_version`` (and sometimes other keys) BEFORE the first
    ``[section]`` header, which configparser rejects. We split those preamble
    key=value lines off and parse the rest as INI.
    """
    path = project / "project.godot"
    if not path.is_file():
        raise FileNotFoundError(str(path))
    lines = path.read_text(encoding="utf-8").splitlines()

    preamble: dict[str, str] = {}
    first_section = len(lines)
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            first_section = i
            break
        if stripped and not stripped.startswith((";", "#")) and "=" in stripped:
            key, _, value = stripped.partition("=")
            preamble[key.strip()] = value.strip()

    class _CasePreservingParser(configparser.ConfigParser):
        """configparser with optionxform=str — Godot autoload keys are case-sensitive."""

        def __init__(self) -> None:
            super().__init__(interpolation=None, delimiters=("=",))
            self.optionxform = str  # type: ignore[method-assign]

    parser = _CasePreservingParser()
    parser.read_string("\n".join(lines[first_section:]))

    has_app = parser.has_section("application")
    name = parser.get("application", "config/name", fallback="") if has_app else ""
    name = _unquote(name)
    main_scene = parser.get("application", "run/main_scene", fallback="") if has_app else ""
    main_scene = _unquote(main_scene)
    # config/features=PackedStringArray("4.7", "GL Compatibility") -> pull quoted items.
    features_raw = parser.get("application", "config/features", fallback="") if has_app else ""
    features = re.findall(r'"([^"]*)"', features_raw)

    autoloads: dict[str, str] = {}
    if parser.has_section("autoload"):
        for key in parser.options("autoload"):
            # Values look like "*res://path/to.gd" (quoted in the file); strip
            # surrounding quotes, then the leading '*' singleton marker.
            autoloads[key] = _unquote(parser.get("autoload", key)).lstrip("*")

    return {
        "name": name,
        "main_scene": main_scene,
        "features": features,
        "autoloads": autoloads,
        "config_version": preamble.get("config_version", ""),
    }


async def project_info(args: dict[str, Any]) -> dict[str, Any]:
    """Godot project metadata: name, main scene, autoloads (offline, no session)."""
    project = _resolve_project(args.get("project"))
    if project is None:
        return _err("project directory not found", project=args.get("project"))
    loop = asyncio.get_running_loop()
    try:
        info = await loop.run_in_executor(None, _parse_project_godot, project)
    except (FileNotFoundError, configparser.Error, OSError) as exc:
        return _err(f"could not read project.godot: {exc}")
    return _ok({"project": str(project), **info})