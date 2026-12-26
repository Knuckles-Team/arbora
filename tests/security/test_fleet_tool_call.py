"""One fleet tool call assembles fleet arguments and decodes the result."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from mcp.types import ToolAnnotations

from arbora.core.settings import RuntimeConfig
from arbora.fleet_tool_call import (
    FleetToolCallError,
    call_fleet_tool,
    run_coroutine,
)

_ACTOR = SimpleNamespace(actor_id="person-1", tenant_id="acme")


class _Client:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail

    async def __aenter__(self) -> _Client:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def call_tool(self, tool: str, arguments: dict) -> object:
        if self.fail:
            raise RuntimeError("down")
        self.calls.append((tool, arguments))
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps({"ok": 1}))])


@pytest.mark.parametrize(
    ("style", "expected"),
    [
        ("json", {"action": "list", "params_json": '{"a": 1}'}),
        ("args", {"action": "list", "a": 1}),
    ],
)
def test_arguments_and_decode(style: str, expected: dict) -> None:
    client = _Client()
    result = run_coroutine(
        call_fleet_tool(
            read_only=False,
            tool="t",
            server="s",
            actor=_ACTOR,
            action="list",
            params={"a": 1},
            params_style=style,
            client=client,
        )
    )
    assert result == {"ok": 1}
    assert client.calls == [("t", expected)]


def test_failure_is_typed_and_hides_arguments() -> None:
    with pytest.raises(FleetToolCallError) as info:
        run_coroutine(
            call_fleet_tool(
                read_only=False,
                tool="t",
                server="s",
                actor=_ACTOR,
                params={"secret": "v"},
                client=_Client(True),
            )
        )
    assert "v" not in str(info.value).replace("fleet", "")


def test_unconfigured_server_refuses(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers": {}}')
    monkeypatch.setenv("ARBORA_MCP_CONFIG_FILE", str(config))
    with pytest.raises(FleetToolCallError):
        run_coroutine(
            call_fleet_tool(
                read_only=False,
                tool="t",
                server="missing",
                actor=_ACTOR,
                config=RuntimeConfig(),
            )
        )


def test_a_call_without_the_view_of_the_host_refuses() -> None:
    """The process environment is no substitute for it (ARBORA-HOST-R039.11)."""
    with pytest.raises(FleetToolCallError, match="HOST_CONFIG_MISSING"):
        run_coroutine(
            call_fleet_tool(
                read_only=False,
                tool="t",
                url="https://conn.invalid/mcp",
                actor=_ACTOR,
                exchange=lambda _audience: "token",
            )
        )


class _Listing(_Client):
    tools: tuple[tuple[str, bool | None], ...] = ()
    schema: dict[str, object] | None = None

    def offering(self, *tools: tuple[str, bool | None]) -> _Listing:
        self.tools = tools
        return self

    async def list_tools(self) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(
                name=name,
                input_schema=self.schema,
                annotations=None
                if read is None
                else ToolAnnotations(read_only_hint=read),
            )
            for name, read in self.tools
        ]


def _read_only(client: _Client, tool: str, **params: object) -> object:
    return run_coroutine(
        call_fleet_tool(
            tool=tool,
            params=params,
            server="s",
            actor=_ACTOR,
            client=client,
            read_only=True,
        )
    )


@pytest.mark.spec("ARBORA-OPS-R918.30")
def test_a_read_only_call_takes_a_declared_read() -> None:
    client = _Listing().offering(("forecast", True))
    assert _read_only(client, "forecast") == {"ok": 1}


@pytest.mark.spec("ARBORA-OPS-R918.30")
@pytest.mark.parametrize("tool", ["write", "silent", "unlisted"])
def test_a_read_only_call_refuses_every_other_tool(tool: str) -> None:
    client = _Listing().offering(("write", False), ("silent", None))
    with pytest.raises(FleetToolCallError, match="APPROVAL_REQUIRED"):
        _read_only(client, tool)
    assert client.calls == []


@pytest.mark.spec("ARBORA-FLEET-R077.1")
def test_a_read_only_call_refuses_a_confirmation() -> None:
    """Neither the caller's ``confirm`` nor a tool that asks for one passes as a read."""
    client = _Listing().offering(("forecast", True))
    with pytest.raises(FleetToolCallError, match="APPROVAL_REQUIRED"):
        _read_only(client, "forecast", confirm=True)
    client.schema = {"properties": {"confirm": {"type": "boolean"}}}
    with pytest.raises(FleetToolCallError, match="APPROVAL_REQUIRED"):
        _read_only(client, "forecast")
    assert client.calls == []
