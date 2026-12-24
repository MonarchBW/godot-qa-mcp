"""CLI flag tests: --help/-h/--version exit 0 immediately, before stdio.

Root cause guard: previously any argument other than --emit-config fell
through to server.run("stdio") and blocked on stdin, so `godot-qa-mcp --help`
hung. These tests pin the fix — help/version must print and exit without ever
starting the MCP server.
"""

from __future__ import annotations

import pytest

from godot_qa_mcp import server


def _no_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if the stdio loop (or server build) is ever reached."""

    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("MCP server startup reached during help/version")

    monkeypatch.setattr(server, "build_server", _boom)
    monkeypatch.setattr(server.MCPServer, "run", _boom)


def test_cli_help_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        server.main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "--emit-config" in out
    assert "{opencode,cline}" in out
    assert "GODOT_QA_PRESET" in out
    assert "stdio" in out


def test_cli_help_short_flag_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        server.main(["-h"])
    assert excinfo.value.code == 0
    assert "usage:" in capsys.readouterr().out.lower()


def test_cli_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        server.main(["--version"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out.strip()
    assert out == f"godot-qa-mcp {server._package_version()}"


def test_cli_help_and_version_never_start_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_stdio(monkeypatch)
    for flag in ("--help", "-h", "--version"):
        with pytest.raises(SystemExit) as excinfo:
            server.main([flag])
        assert excinfo.value.code == 0


def test_cli_unknown_flag_still_falls_through_to_stdio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-help flags keep the old behavior: reach server.run("stdio")."""
    seen: list[str] = []

    class _FakeServer:
        def run(self, transport: str) -> None:
            seen.append(transport)

    monkeypatch.setattr(server, "build_server", lambda preset: _FakeServer())
    code = server.main(["--totally-unknown-flag"])
    assert code == 0
    assert seen == ["stdio"]
