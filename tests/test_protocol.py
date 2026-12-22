"""Protocol schema tests: encode/decode round-trips for every message type."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from godot_qa_mcp.protocol import (
    Event,
    Goodbye,
    Hello,
    Req,
    Res,
    decode,
    encode,
)


def test_hello_roundtrip() -> None:
    msg = Hello(role="runtime", token="abc123")
    parsed = decode(encode(msg))
    assert isinstance(parsed, Hello)
    assert parsed.role == "runtime"
    assert parsed.token == "abc123"
    assert parsed.protocol_version == 1


def test_req_res_roundtrip() -> None:
    req = Req(id="r1", tool="qa_run", args={"mode": "logic"})
    parsed_req = decode(encode(req))
    assert isinstance(parsed_req, Req)
    assert parsed_req.tool == "qa_run"

    res = Res(id="r1", ok=True, data={"exit": 0})
    parsed_res = decode(encode(res))
    assert isinstance(parsed_res, Res)
    assert parsed_res.ok is True


def test_event_roundtrip() -> None:
    ev = Event(type="diag", payload={"file": "main.gd", "line": 3})
    parsed = decode(encode(ev))
    assert isinstance(parsed, Event)
    assert parsed.type == "diag"


def test_goodbye_roundtrip() -> None:
    parsed = decode(encode(Goodbye(role="editor")))
    assert isinstance(parsed, Goodbye)


def test_decode_rejects_garbage() -> None:
    with pytest.raises(json.JSONDecodeError):
        decode("{not json")


def test_hello_rejects_bad_role() -> None:
    with pytest.raises(ValidationError):
        Hello(role="hacker", token="x")  # type: ignore[arg-type]