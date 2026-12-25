"""A lost answer of a connector on a port is told as unknown, never as a refusal (R103.6).

The server is a plain socket, so each kind of loss is what the network really gives: the
call has arrived each time, and the client library makes another error of each one.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import mcp.types
import pytest
from scion_sdk.vendor_extractors.enterprise_contract import EnterpriseResult

from arbora.fleet import child_outcome, proxied_calls
from arbora.fleet.child_outcome import (
    CallEvent,
    CallState,
    ChildCall,
    ChildCallTransitionIllegal,
)
from arbora.fleet.child_resilience import MCPError
from arbora.fleet.gateway_ops import _child_error_code as _code
from arbora.fleet.gateway_ops import _child_error_text
from arbora.fleet.server_class import ServerClass
from arbora.fleet.server_registry import install_registry_view
from arbora.fleet.unsent import Unsent
from tests.fleet.conftest import stdio_fleet_authority  # noqa: F401
from tests.fleet.test_approval_voucher import Host

pytestmark = [
    pytest.mark.spec("ARBORA-FLEET-R103.6"),
    pytest.mark.usefixtures("stdio_fleet_authority"),
]

SSE = b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
#: What the server writes after the call has arrived; then it closes the connection.
LOST = {
    "the stream ends": SSE + b"connection: close\r\n\r\n: hi\n\n",
    "the stream breaks off": SSE + b"transfer-encoding: chunked\r\n\r\n5\r\n: hi\n\r\n",
    "the connection drops": b"",
    "a proxy says 502": b"HTTP/1.1 502 Bad Gateway\r\ncontent-length: 2\r\n\r\nno",
    "a proxy says 504": b"HTTP/1.1 504 Gateway Timeout\r\ncontent-length: 0\r\n\r\n",
    "the text is cut": b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
    b'content-length: 4\r\n\r\n{"js',
}


#: The answer to the call: an error of the protocol, or the result of the tool.
_KINDS = {False: ("error", "400 Bad Request"), True: ("result", "200 OK")}


def _json(body: dict[str, Any], status: str = "200 OK") -> bytes:
    text = json.dumps(body).encode()
    head = f"HTTP/1.1 {status}\r\nmcp-session-id: s\r\ncontent-type: application/json"
    return f"{head}\r\ncontent-length: {len(text)}\r\n\r\n".encode() + text


def _tool(name: str, reads: bool) -> dict[str, Any]:
    hints = {"readOnlyHint": reads, "destructiveHint": not reads}
    return {"name": name, "inputSchema": {"type": "object"}, "annotations": hints}


class Server:
    """An MCP server that answers everything but the call."""

    def __init__(self) -> None:
        self.arrived: list[str] = []
        self.writes: bytes | dict[str, Any] = b""

    def _answer(self, asked: dict[str, Any]) -> bytes:
        known = {
            "initialize": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "x", "version": "1"},
            },
            "tools/list": {"tools": [_tool("wipe", False), _tool("look", True)]},
        }
        if asked.get("method") == "tools/call":
            self.arrived.append(asked["params"]["name"])
            if isinstance(self.writes, bytes):
                return self.writes
            kind, status = _KINDS["isError" in self.writes]
            return _json(
                {"jsonrpc": "2.0", "id": asked["id"], kind: self.writes}, status
            )
        if asked.get("method") in known:
            result = known[asked["method"]]
            return _json({"jsonrpc": "2.0", "id": asked["id"], "result": result})
        return b"HTTP/1.1 202 Accepted\r\ncontent-length: 0\r\n\r\n"

    async def handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        with contextlib.suppress(Exception):
            head = (await r.readuntil(b"\r\n\r\n")).decode().lower()
            length = [
                line.partition(":")[2]
                for line in head.split("\r\n")
                if line.startswith("content-length")
            ]
            asked = json.loads(await r.readexactly(int(length[0]))) if length else {}
            w.write(
                self._answer(asked)
                if head.startswith("post")
                else b"HTTP/1.1 405 No\r\ncontent-length: 0\r\n\r\n"
            )
            await w.drain()
        w.close()


@contextlib.asynccontextmanager
async def _served(
    server: Any, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[Host, Any]]:
    listening = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    address = listening.sockets[0].getsockname()[1]
    entry = {"url": f"http://127.0.0.1:{address}/mcp", "kind": "connector"}
    try:
        yield await Host(folder, monkeypatch, {"ported": entry}).start(), server
    finally:
        listening.close()
        install_registry_view(None)


@pytest.fixture
async def port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[Host, Server]]:
    async with _served(Server(), tmp_path, monkeypatch) as served:
        yield served


@pytest.mark.parametrize("loss", LOST)
async def test_a_call_that_arrived_and_brought_no_answer_is_unknown(
    port: tuple[Host, Server], loss: str
) -> None:
    host, server = port
    server.writes = LOST[loss]
    answer = await host.call(server="ported", plan=None)
    assert server.arrived == ["wipe"]
    assert _code(answer) == "INDETERMINATE", answer
    assert "may have run" in answer.structured_content["error"]["message"]


class Kept(Server):
    """It answers over one kept connection, and that one breaks as it gets the call."""

    #: How many requests came over the connection that brought the call, before it.
    before = 0

    async def handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        with contextlib.suppress(Exception):
            for before in itertools.count():
                head = (await r.readuntil(b"\r\n\r\n")).decode().lower()
                if not head.startswith("post"):
                    w.write(b"HTTP/1.1 405 No\r\ncontent-length: 0\r\n\r\n")
                    continue
                size = re.search(r"content-length: (\d+)", head)
                assert size is not None
                answer = self._answer(json.loads(await r.readexactly(int(size[1]))))
                if not answer:
                    self.before = before
                    break
                w.write(answer)
                await w.drain()
        w.transport.abort()


async def test_a_kept_connection_that_breaks_with_the_call_leaves_it_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call left arbora over a connection that worked until then."""
    async with _served(Kept(), tmp_path, monkeypatch) as (host, server):
        answer = await host.call(server="ported", plan=None)
    assert server.arrived == ["wipe"] and server.before > 0
    assert _code(answer) == "INDETERMINATE" and not isinstance(answer, Unsent)


class Silent(Server):
    """It takes the call and never answers it."""

    async def handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        kept, self.silent = w.write, False

        def write(answer: Any) -> None:
            self.silent = not answer
            kept(answer)

        w.write = write  # type: ignore[method-assign, assignment]
        close = w.close
        w.close = lambda: None  # type: ignore[method-assign]
        await super().handle(r, w)
        if self.silent:
            await asyncio.sleep(30)
        close()


async def test_a_call_without_an_answer_is_no_slow_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(proxied_calls, "_child_call_timeout", lambda *_: 2.0)
    async with _served(Silent(), tmp_path, monkeypatch) as (host, server):
        answer = await host.call(server="ported", plan=None)
    assert server.arrived == ["wipe"]
    assert _code(answer) == "TIMEOUT" and not isinstance(answer, Unsent)


@pytest.mark.parametrize("loss", LOST)
async def test_the_lost_answer_of_a_read_is_an_ordinary_failure(
    port: tuple[Host, Server], loss: str
) -> None:
    host, server = port
    server.writes = LOST[loss]
    answer = await host.call("look", server="ported", plan=None)
    assert server.arrived == ["look"]
    assert _code(answer) in {"CHILD_REFUSED", "UNAVAILABLE"}


@pytest.mark.parametrize(
    ("error", "code"),
    [
        ({"code": -32602, "message": "Invalid parameters"}, "CHILD_REFUSED"),
        ({"code": -32601, "message": "Method not found"}, "CHILD_REFUSED"),
        ({"code": -32600, "message": "Session not found"}, "UNAVAILABLE"),
        (
            {
                "code": -32000,
                "message": "no",
                "data": {"stage": "before_effect", "reason": "approval_expired"},
            },
            "CHILD_NOT_EXECUTED",
        ),
        # Any other error can come after a part of the work.
        ({"code": -32603, "message": "Internal error"}, "INDETERMINATE"),
        ({"code": -32600, "message": "Invalid request"}, "INDETERMINATE"),
    ],
)
async def test_only_a_server_that_began_nothing_gives_a_certain_refusal(
    port: tuple[Host, Server], error: dict[str, Any], code: str
) -> None:
    host, server = port
    server.writes = error
    answer = await host.call(server="ported", plan=None)
    assert (server.arrived, _code(answer)) == (["wipe"], code)


@pytest.mark.parametrize("nested", [True, False])
async def test_a_tool_that_ran_can_not_say_that_nothing_was_done(
    port: tuple[Host, Server], nested: bool
) -> None:
    """Its own result is a refusal, whatever word of arbora it takes."""
    host, server = port
    said = {"code": "CHILD_NOT_EXECUTED", "message": "nothing was done"}
    content = {"error": said} if nested else said
    server.writes = {"content": [], "isError": True, "structuredContent": content}
    answer = await host.call(server="ported", plan=None)
    assert (server.arrived, _code(answer)) == (["wipe"], "CHILD_REFUSED")
    assert _child_error_text(answer) == "nothing was done"
    held = host.mux.fleet.declarations
    assert held.takes_standing("ported", "wipe")


async def test_a_connector_that_is_not_there_was_sent_nothing(
    port: tuple[Host, Server], monkeypatch: pytest.MonkeyPatch
) -> None:
    host, server = port
    monkeypatch.setattr(Server, "_answer", lambda _self, _asked: b"")
    answer = await host.call(server="ported", plan=None)
    assert server.arrived == [] and _code(answer) in {"CHILD_REFUSED", "UNAVAILABLE"}


WRITES = SimpleNamespace(annotations=None)
LEGAL = {
    ("prepared", "send"): "sent",
    ("sent", "answer"): "answered",
    ("sent", "lose"): "unknown",
    ("answered", "lose"): "unknown",
}


@pytest.mark.parametrize("state", CallState)
@pytest.mark.parametrize("event", CallEvent)
def test_the_state_of_a_call_moves_only_along_its_edges(
    state: CallState, event: CallEvent
) -> None:
    call = ChildCall()
    call.state = state
    wanted = LEGAL.get((state.value, event.value))
    if wanted is not None:
        call.fire(event)
        assert call.state == wanted
        return
    with pytest.raises(ChildCallTransitionIllegal) as refused:
        call.fire(event)
    assert (refused.value.from_state, refused.value.event) == (state, event)
    assert call.state is state


def test_an_answer_that_is_lost_on_the_way_out_is_unknown() -> None:
    """The session fails to close after the result was there: the call did run."""
    call = ChildCall()
    call.send(WRITES)
    call.fire(CallEvent.ANSWER)
    late = MCPError(mcp.types.INVALID_PARAMS, "of another request")
    assert call.failed("wiper", [late]) and call.state is CallState.UNKNOWN


BEGAN_NOTHING = MCPError(mcp.types.INVALID_PARAMS, "no such argument")
NOT_RUN = MCPError(-32000, "refused", {"stage": "before_effect", "reason": "no_key"})


@pytest.mark.parametrize(
    ("server_class", "leaves", "unknown"),
    [
        (ServerClass.CONNECTOR, [BEGAN_NOTHING], False),
        (ServerClass.CONNECTOR, [BEGAN_NOTHING, ConnectionResetError()], True),
        (ServerClass.CONNECTOR, [NOT_RUN], False),
        (ServerClass.CONNECTOR, [], True),
        (ServerClass.EXTERNAL, [BEGAN_NOTHING], True),
        (ServerClass.EXTERNAL, [MCPError(-32600, "Session terminated")], True),
        (ServerClass.EXTERNAL, [NOT_RUN], True),
    ],
)
def test_only_an_own_connector_says_that_nothing_began_and_nothing_else_failed(
    monkeypatch: pytest.MonkeyPatch,
    server_class: ServerClass,
    leaves: list[Exception],
    unknown: bool,
) -> None:
    policy = SimpleNamespace(server_class=server_class)
    monkeypatch.setattr(child_outcome, "policy_for", lambda _server: policy)
    call = ChildCall()
    call.send(WRITES)
    assert call.failed("shop", leaves) is unknown


def _refused(code: str) -> dict[str, Any]:
    return {"refused": True, "code": code, "detail": "RuntimeError"}


def _outcome(reason: str, *attempts: dict[str, Any]) -> dict[str, Any]:
    """A refused ``PlatformResult`` of the SDK, with the fields that bind it."""
    ids = ("tenant_id", "principal_id", "connector_id", "platform_id", "channel_id")
    return {
        **dict.fromkeys(("request_id", "request_digest", "operation", *ids), "one"),
        "outcome": "refused",
        "reason": reason,
        "attempts": list(attempts),
    }


def _enterprise(outcome: str, reason: str) -> dict[str, Any]:
    """A result of the SDK's own closed type, as a connector returns it."""
    request = ("request_id", "tenant", "company_id", "connector", "contract_revision")
    result: dict[str, Any] = dict.fromkeys(request, "one")
    result |= {"operation": "create_invoice", "outcome": outcome, "reason": reason}
    return EnterpriseResult(**result).model_dump(mode="json")


TRIED = {"backend_id": "a", "outcome": "failed"}


@pytest.mark.spec("ARBORA-FLEET-R103.9")
@pytest.mark.parametrize(
    ("said", "acting", "reading"),
    [
        (_refused("SCOPE_NOT_ALLOWED"), "SCOPE_NOT_ALLOWED", "SCOPE_NOT_ALLOWED"),
        (_refused("UPSTREAM_ERROR"), "INDETERMINATE", "UPSTREAM_ERROR"),
        (_refused("RATE_LIMITED"), "INDETERMINATE", "RATE_LIMITED"),
        (_refused("SOMETHING_NEW"), "INDETERMINATE", "SOMETHING_NEW"),
        (_outcome("no_backend"), "no_backend", "no_backend"),
        (_outcome("timeout"), "INDETERMINATE", "timeout"),
        (_outcome("no_backend", TRIED), "INDETERMINATE", "no_backend"),
        # The write was done, and its receipt was refused.
        (_enterprise("refused", "unauthorized"), "INDETERMINATE", "unauthorized"),
        (
            _enterprise("refused", "invalid_request"),
            "invalid_request",
            "invalid_request",
        ),
        (_enterprise("failed", "invalid_request"), "INDETERMINATE", "invalid_request"),
        ({"refused": True, "code": 500}, "INDETERMINATE", "CHILD_REFUSED"),
        (_enterprise("failed", "backend_failed"), "INDETERMINATE", "backend_failed"),
    ],
)
async def test_a_returned_refusal_is_an_error_with_its_code(
    port: tuple[Host, Server], said: dict[str, Any], acting: str, reading: str
) -> None:
    """The connector marks no error; a failure behind it may have changed something."""
    host, server = port
    text = {"type": "text", "text": json.dumps(said)}
    server.writes = {"content": [text], "isError": False, "structuredContent": said}
    for tool, code in (("wipe", acting), ("look", reading)):
        answer = await host.call(tool, server="ported", plan=None)
        assert answer.is_error is True
        assert _code(answer) == code
    assert server.arrived == ["wipe", "look"]


@pytest.mark.spec("ARBORA-FLEET-R103.9")
@pytest.mark.parametrize(
    "said",
    [
        {"error": "no"},
        {"refused": "yes", "code": "UPSTREAM_ERROR"},
        {"refused": True},
        {"row": _refused("UPSTREAM_ERROR")},
        {"rows": [{"outcome": "refused"}]},
        {"outcome": "failed", "reason": "the build is red"},
        {"outcome": "refused", "claim": "c1", "reason": "no evidence"},
        {"outcome": "refused", "payment_id": "p1", "reason": "unauthorized"},
        {**_outcome("no_backend"), "reason": "the bank declined"},
        {**_outcome("no_backend"), "reason": {"a": 1}},
        None,
    ],
)
async def test_nothing_else_is_taken_for_a_refusal(
    port: tuple[Host, Server], said: dict[str, Any] | None
) -> None:
    host, server = port
    text = {"type": "text", "text": json.dumps(_refused("UPSTREAM_ERROR"))}
    server.writes = {"content": [text], "isError": False, "structuredContent": said}
    answer = await host.call(server="ported", plan=None)
    assert answer.is_error is False and answer.structured_content == said


@pytest.mark.spec("ARBORA-FLEET-R103.9")
@pytest.mark.parametrize(
    ("server_class", "marked", "code", "told"),
    [
        (ServerClass.CONNECTOR, False, "WRITE_NOT_APPROVED", "WRITE_NOT_APPROVED"),
        (ServerClass.EXTERNAL, True, "WRITE_NOT_APPROVED", "INDETERMINATE"),
        (ServerClass.CONNECTOR, True, "APP_NOT_READY", "APP_NOT_READY"),
        (ServerClass.CONNECTOR, True, "UPSTREAM_ERROR", "INDETERMINATE"),
    ],
)
def test_who_is_believed_that_nothing_was_done(
    monkeypatch: pytest.MonkeyPatch,
    server_class: ServerClass,
    marked: bool,
    code: str,
    told: str,
) -> None:
    policy = SimpleNamespace(server_class=server_class)
    monkeypatch.setattr(child_outcome, "policy_for", lambda _server: policy)
    result = mcp.types.CallToolResult.model_validate(
        {"content": [], "isError": marked, "structuredContent": _refused(code)}
    )
    answer = child_outcome.answer_in_the_pool("shop", WRITES, result)
    assert (answer.is_error, _code(answer)) == (True, told)


@pytest.mark.spec("ARBORA-FLEET-R103.9")
@pytest.mark.parametrize("said", [_refused("UPSTREAM_ERROR"), _outcome("no_backend")])
def test_an_outside_server_does_not_know_these_shapes(
    monkeypatch: pytest.MonkeyPatch, said: dict[str, Any]
) -> None:
    """What it answers without an error mark is its answer, whatever words it uses."""
    policy = SimpleNamespace(server_class=ServerClass.EXTERNAL)
    monkeypatch.setattr(child_outcome, "policy_for", lambda _server: policy)
    result = mcp.types.CallToolResult.model_validate(
        {"content": [], "isError": False, "structuredContent": said}
    )
    assert child_outcome.answer_in_the_pool("shop", WRITES, result) is result
