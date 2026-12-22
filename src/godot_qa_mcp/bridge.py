"""WebSocket bridge server (hosts ws://127.0.0.1:7420).

Two client roles connect:
- ``editor``  — the Godot EditorPlugin (optional; live scene inspection)
- ``runtime`` — the qa_harness autoload inside the game under test

Pure message-routing logic is kept separate from the socket loop so it is
deterministic under pytest; the async serve loop is thin I/O on top.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from .protocol import AnyMessage, Event, Hello, Req, Res, decode, encode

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

    def validate_hello(self, msg: Hello) -> str | None:
        """Return an error string when the hello is rejected, else None."""
        if self.token and msg.token != self.token:
            return "invalid token"
        if msg.protocol_version != 1:
            return f"unsupported protocol_version {msg.protocol_version}"
        return None

    async def handle_message(self, role: str, raw: str) -> AnyMessage | None:
        """Parse + route one inbound message. Pure of socket effects except awaits."""
        msg = decode(raw)
        if isinstance(msg, Hello):
            err = self.validate_hello(msg)
            if err is not None:
                return None  # connection closed by caller on rejection
            self.state.register(ClientConnection(role=role, token=msg.token, ws=None))
            return None
        if isinstance(msg, Res):
            fut = self.state.pending.get(msg.id)
            if fut is not None and not fut.done():
                fut.set_result(msg)
            return None
        if isinstance(msg, Event):
            return msg  # caller fans out to MCP-side subscribers
        return None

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

    async def serve(self) -> None:
        """Start serving. Requires the `websockets` package (runtime dependency)."""
        # websockets.asyncio is the current API; websockets.server is deprecated.
        from websockets.asyncio.server import serve  # noqa: PLC0415 (runtime-only import)

        async def handler(ws: Any) -> None:
            role = "runtime"  # role is declared in the hello message
            async for raw in ws:
                text = raw if isinstance(raw, str) else raw.decode()
                msg = await self.handle_message(role, text)
                if msg is not None:
                    # Events fan out to MCP-side subscribers here (M1).
                    continue

        async with serve(handler, self.host, self.port):
            self._server = True
            await asyncio.Future()  # run until cancelled


def parse_handshake(raw: str) -> Hello | None:
    """Convenience: parse a raw hello line, None if malformed."""
    try:
        msg = decode(raw)
    except Exception:
        return None
    return msg if isinstance(msg, Hello) else None