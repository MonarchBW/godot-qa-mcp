"""WebSocket bridge server (hosts ws://127.0.0.1:7420).

Two client roles connect:
- ``editor``  — the Godot EditorPlugin (optional; live scene inspection)
- ``runtime`` — the qa_harness autoload inside the game under test

Pure message-routing logic is kept separate from the socket loop so it is
deterministic under pytest; the async serve loop is thin I/O on top.

M1: live ``ws`` stored on ClientConnection, bad-token hellos rejected by
closing the connection, and Events fanned out to MCP-side subscribers.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from typing import Any

from websockets.exceptions import ConnectionClosed

from .protocol import ErrorMessage, Event, Goodbye, Hello, Req, Res, decode, encode

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7420


@dataclass
class ClientConnection:
    role: str
    token: str
    ws: Any  # websockets.asyncio.server.ServerConnection (typed loosely to keep M0 light)
    alive: bool = True


def _empty_clients() -> dict[str, ClientConnection]:
    return {}


def _empty_pending() -> dict[str, asyncio.Future[Any]]:
    return {}


@dataclass
class BridgeState:
    """Routing state: who is connected, pending requests, event subscribers."""

    clients: dict[str, ClientConnection] = field(default_factory=_empty_clients)
    pending: dict[str, asyncio.Future[Any]] = field(default_factory=_empty_pending)

    def register(self, conn: ClientConnection) -> None:
        self.clients[conn.role] = conn

    def unregister(self, role: str) -> None:
        self.clients.pop(role, None)

    def has_role(self, role: str) -> bool:
        return role in self.clients


class BridgeServer:
    """Async WebSocket server with token-gated hello handshake."""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, token: str = "") -> None:
        self.host = host
        self.port = port
        self.token = token
        self.state = BridgeState()
        self._server: Any = None
        self._subscribers: list[asyncio.Queue[Event]] = []
        self.bound_port: int = port

    # --- handshake / validation (pure, no socket effects) ---

    def validate_hello(self, msg: Hello) -> str | None:
        """Return an error string when the hello is rejected, else None."""
        if self.token and msg.token != self.token:
            return "invalid token"
        if msg.protocol_version != 1:
            return f"unsupported protocol_version {msg.protocol_version}"
        return None

    # --- event fan-out to MCP-side subscribers ---

    def subscribe_events(self) -> asyncio.Queue[Event]:
        """Register a subscriber queue; Events are pushed as they arrive."""
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=256)
        self._subscribers.append(queue)
        return queue

    def unsubscribe_events(self, queue: asyncio.Queue[Event]) -> None:
        if queue in self._subscribers:
            self._subscribers.remove(queue)

    def _fanout(self, event: Event) -> None:
        for queue in self._subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Slow subscriber: drop the oldest so live events keep flowing.
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(event)

    # --- message routing ---

    async def handle_message(self, ws: Any, raw: str) -> Event | None:
        """Parse + route one inbound message.

        Returns an Event when one arrived (already fanned out), else None.
        Closes ``ws`` on a rejected hello (bad token / protocol version).
        """
        try:
            msg = decode(raw)
        except Exception:
            await _safe_close(ws, "malformed message")
            return None
        if isinstance(msg, Hello):
            err = self.validate_hello(msg)
            if err is not None:
                # Plan §2: tell the client why it was rejected, then close.
                await _safe_send(
                    ws,
                    encode(ErrorMessage(code="unauthorized", message=err)),
                )
                await _safe_close(ws, err)
                return None
            self.state.register(ClientConnection(role=msg.role, token=msg.token, ws=ws))
            return None
        if isinstance(msg, Goodbye):
            self._forget(ws)
            return None
        if isinstance(msg, Res):
            fut = self.state.pending.get(msg.id)
            if fut is not None and not fut.done():
                fut.set_result(msg)
            return None
        if isinstance(msg, Event):
            self._fanout(msg)
            return msg
        return None

    def _forget(self, ws: Any) -> None:
        """Remove any client registered on this socket."""
        for role, conn in list(self.state.clients.items()):
            if conn.ws is ws:
                self.state.unregister(role)

    async def send_req(self, role: str, req: Req, timeout: float = 30.0) -> Res:
        """Send a tool request to a connected role and await its Res."""
        conn = self.state.clients.get(role)
        if conn is None or conn.ws is None:
            raise RuntimeError(f"no connected client with role {role!r}")
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self.state.pending[req.id] = fut
        await conn.ws.send(encode(req))
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self.state.pending.pop(req.id, None)

    async def wait_for_role(self, role: str, timeout: float) -> ClientConnection:
        """Block until a client with ``role`` completes a valid hello."""
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            conn = self.state.clients.get(role)
            if conn is not None and conn.ws is not None:
                return conn
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError(f"no {role!r} client connected within {timeout}s")
            await asyncio.sleep(0.05)

    # --- serve loop ---

    def _make_handler(self) -> Any:
        async def handler(ws: Any) -> None:
            try:
                async for raw in ws:
                    text = raw if isinstance(raw, str) else raw.decode()
                    await self.handle_message(ws, text)
            except (ConnectionClosed, ConnectionError, OSError):
                # Game killed / socket yanked mid-stream: expected on shutdown.
                pass
            finally:
                self._forget(ws)

        return handler

    async def start(self) -> int:
        """Start serving in the background; returns the bound port.

        Port 0 selects an ephemeral port (used by tests and by qa_run when
        several sessions overlap).
        """
        from websockets.asyncio.server import serve  # noqa: PLC0415 (runtime-only import)

        self._server = await serve(self._make_handler(), self.host, self.port)
        self.bound_port = self._server.sockets[0].getsockname()[1]
        return self.bound_port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def serve_forever(self) -> None:
        """Run until cancelled (legacy entry; prefer start/stop)."""
        await self.start()
        try:
            await asyncio.Future()  # run until cancelled
        finally:
            await self.stop()


async def _safe_close(ws: Any, reason: str) -> None:
    with contextlib.suppress(Exception):
        await ws.close(code=1008, reason=reason[:120])


async def _safe_send(ws: Any, text: str) -> None:
    with contextlib.suppress(Exception):
        await ws.send(text)


def parse_handshake(raw: str) -> Hello | None:
    """Convenience: parse a raw hello line, None if malformed."""
    try:
        msg = decode(raw)
    except Exception:
        return None
    return msg if isinstance(msg, Hello) else None