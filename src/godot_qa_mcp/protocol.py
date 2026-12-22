"""WebSocket protocol schemas shared by the Python server and the Godot harness.

Pure data definitions only — no I/O — so they stay deterministic under pytest.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Role = Literal["editor", "runtime"]
EventType = Literal["frame", "diag", "log", "state", "hello", "goodbye"]


class Hello(BaseModel):
    """First message from any client (editor plugin or runtime harness)."""

    type: Literal["hello"] = "hello"
    role: Role
    token: str
    protocol_version: int = 1


class Goodbye(BaseModel):
    type: Literal["goodbye"] = "goodbye"
    role: Role


class Req(BaseModel):
    """Server -> client command request."""

    type: Literal["req"] = "req"
    id: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class Res(BaseModel):
    """Client -> server result for a Req."""

    type: Literal["res"] = "res"
    id: str
    ok: bool
    data: Any = None
    error: str | None = None


class Event(BaseModel):
    """Client -> server streaming event (frames, diagnostics, logs, state)."""

    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    code: str
    message: str


AnyMessage = Hello | Goodbye | Req | Res | Event | ErrorMessage


def encode(msg: BaseModel) -> str:
    """Serialize a protocol message to JSON (single line, no pretty-print)."""
    return msg.model_dump_json()


def decode(raw: str) -> AnyMessage:
    """Parse one JSON line into the matching protocol message type."""
    import json

    data: dict[str, Any] = json.loads(raw)
    kind = data.get("type")
    if kind == "hello":
        return Hello.model_validate(data)
    if kind == "goodbye":
        return Goodbye.model_validate(data)
    if kind == "error":
        return ErrorMessage.model_validate(data)
    if kind == "req" or "tool" in data:
        return Req.model_validate(data)
    if kind == "res" or "ok" in data:
        return Res.model_validate(data)
    return Event.model_validate(data)