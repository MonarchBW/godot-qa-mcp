"""Bridge WebSocket wiring: token gate, hello registration, Req/Res round-trip.

The harness (Godot side) speaks the same protocol; these tests stand in for
it with a real websockets client so the M1 handshake path is exercised end to
end without spawning Godot.
"""

from __future__ import annotations

import asyncio

import websockets

from godot_qa_mcp.bridge import BridgeServer
from godot_qa_mcp.protocol import ErrorMessage, Hello, Req, Res, decode, encode


def test_bad_token_gets_unauthorized_error_then_close() -> None:
    async def go() -> ErrorMessage:
        server = BridgeServer(port=0, token="secret")
        port = await server.start()
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(encode(Hello(role="runtime", token="wrong")))
                raw = await ws.recv()
                msg = decode(raw)
                assert isinstance(msg, ErrorMessage)
                return msg
        finally:
            await server.stop()

    msg = asyncio.run(go())
    assert msg.code == "unauthorized"
    assert "token" in msg.message


def test_good_hello_registers_role_and_serves_req_res() -> None:
    async def go() -> tuple[str, Res]:
        server = BridgeServer(port=0, token="secret")
        port = await server.start()
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(encode(Hello(role="runtime", token="secret")))
                conn = await server.wait_for_role("runtime", 5.0)
                assert conn.role == "runtime"

                async def client_loop() -> None:
                    async for raw in ws:
                        msg = decode(raw)
                        if isinstance(msg, Req):
                            await ws.send(
                                encode(Res(id=msg.id, ok=True, data={"count": 2}))
                            )
                            return

                task = asyncio.create_task(client_loop())
                req = Req(id="r1", tool="scene_tree", args={})
                res = await server.send_req("runtime", req, timeout=5.0)
                await task
                return conn.role, res
        finally:
            await server.stop()

    role, res = asyncio.run(go())
    assert role == "runtime"
    assert res.ok is True
    assert res.id == "r1"
    assert res.data == {"count": 2}


def test_wait_for_role_times_out_without_client() -> None:
    async def go() -> None:
        server = BridgeServer(port=0, token="secret")
        await server.start()
        try:
            try:
                await server.wait_for_role("runtime", 0.2)
            except TimeoutError:
                return
            raise AssertionError("wait_for_role should time out with no client")
        finally:
            await server.stop()

    asyncio.run(go())