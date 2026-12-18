"""Channel admission, relay, caps, resume and revocation (ARBORA-OPS-R946.2)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from arbora.api.http import workspace_channel
from arbora.api.http.workspace_channel import mount_workspace_channel_route
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_channels import ChannelBroker
from tests.api._workspace_channel_support import FakeRelay, Frame
from tests.api._workspace_support import FakeHost, caller, context, run

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.2")
ALL = ("workspace:read", "workspace:write", "workspace:exec")


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


async def _never(_ticket: Any) -> str | None:
    return None


def _setup(
    *,
    scopes: tuple[str, ...] = ALL,
    relay: FakeRelay | None = None,
    revocation: Any = _never,
    cap: int = 32,
) -> tuple[Any, ChannelBroker, FakeRelay, Clock]:
    clock, relay = Clock(), relay or FakeRelay()
    broker = ChannelBroker(clock=clock, revocation=revocation, cap=cap)
    ctx = context(
        FakeHost(),
        caller(*scopes),
        workspace_channels=broker,
        workspace_channel_relay=relay,
    )
    return ctx, broker, relay, clock


def _open(ctx: Any, kind: str = "terminal", **extra: Any) -> dict[str, Any]:
    params = {"workspace_id": "ws-1", "kind": kind, **extra}
    return asyncio.run(run(ctx, "workspace.channel.open", params))["value"]


def _client(broker: ChannelBroker) -> TestClient:
    app = FastAPI()
    mount_workspace_channel_route(app, broker=broker)
    return TestClient(app)


def _leave(ws: Any, broker: ChannelBroker, principal: str = "person:one") -> None:
    """Close from the client side and wait until the server has finished with the channel.

    The test client cancels the server task as soon as the block exits, so a test waits
    for the real shutdown first.
    """
    ws.close()
    deadline = time.monotonic() + 3
    while broker.count(principal) and time.monotonic() < deadline:
        time.sleep(0.01)


def _url(kind: str = "terminal") -> str:
    return f"/workspaces/ws-1/channel/{kind}"


def _connect(client: TestClient, channel_id: str, kind: str = "terminal") -> Any:
    return client.websocket_connect(
        _url(kind), subprotocols=[f"arbora.channel.{channel_id}"]
    )


def test_channel_admission_bounds_resume_cap_and_revocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The 33rd channel of a principal refuses, and closing one frees its slot.
    ctx, broker, relay, clock = _setup()
    opened = [_open(ctx) for _ in range(32)]
    with pytest.raises(OperationRefused) as limited:
        _open(ctx)
    assert limited.value.code == "CHANNEL_LIMIT" and len(relay.opened) == 32
    asyncio.run(broker.close(opened[0]["channel_id"]))
    assert relay.opened[0].closed and broker.count("person:one") == 31
    _open(ctx)

    # An oversize frame refuses and closes the channel.
    ctx, broker, relay, clock = _setup()
    record = _open(ctx)
    relay.opened[0].limit = 8
    with _connect(_client(broker), record["channel_id"]) as ws:
        ws.send_text("x" * 9)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert (
        closed.value.code == 1009 and closed.value.reason == "CHANNEL_MESSAGE_TOO_LARGE"
    )
    assert relay.opened[0].closed and broker.count("person:one") == 0

    # A stale resume refuses; a good resume reaches the host with its session and sequence.
    ctx, broker, relay, clock = _setup(relay=FakeRelay(fail="CHANNEL_RESUME_EXPIRED"))
    with pytest.raises(OperationRefused) as stale:
        _open(ctx, session_id="sess-1", last_seq=4)
    assert (
        stale.value.code == "CHANNEL_RESUME_EXPIRED" and broker.count("person:one") == 0
    )
    ctx, broker, relay, clock = _setup()
    resumed = _open(ctx, session_id="sess-1", last_seq=4)
    assert relay.calls[0]["resume"] == ("sess-1", 4)
    assert (resumed["session_id"], resumed["last_seq"]) == ("sess-1", 4)

    # A revoked grant closes the channel within 5 s.
    revoked = {"on": False}

    async def revocation(_ticket: Any) -> str | None:
        return "signed out" if revoked["on"] else None

    monkeypatch.setattr(workspace_channel, "REVOCATION_POLL_S", 0.05)
    ctx, broker, relay, clock = _setup(revocation=revocation)
    record = _open(ctx)
    with _connect(_client(broker), record["channel_id"]) as ws:
        revoked["on"] = True
        started = time.monotonic()
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401 and time.monotonic() - started < 5.0
    assert relay.opened[0].closed and broker.count("person:one") == 0


def test_the_upgrade_relays_frames_both_ways_and_the_ticket_is_one_use() -> None:
    ctx, broker, relay, clock = _setup()
    record = _open(ctx, open_params={"terminal_id": "t1"})
    assert relay.calls[0]["params"] == {"workspace_id": "ws-1", "terminal_id": "t1"}
    assert (
        relay.calls[0]["principal"] == "person:one"
        and relay.calls[0]["tenant"] == "tenant:one"
    )
    assert {
        "channel_id",
        "session_id",
        "kind",
        "resume_window_ms",
        "max_message_bytes",
        "replay_bytes",
        "last_seq",
    } <= set(record)
    relay.opened[0].inbox.append(Frame(1, "out"))
    client = _client(broker)
    with _connect(client, record["channel_id"]) as ws:
        assert ws.accepted_subprotocol == f"arbora.channel.{record['channel_id']}"
        assert ws.receive_json() == {"seq": 1, "payload": "out"}
        ws.send_text("ls")
        deadline = time.monotonic() + 2
        while not relay.opened[0].sent and time.monotonic() < deadline:
            time.sleep(0.01)
        _leave(ws, broker)
    assert relay.opened[0].sent == ["ls"]
    # The ticket is used: one answer for used, expired, unknown and mismatched.
    for attempt in (record["channel_id"], "nope" * 6):
        with pytest.raises(WebSocketDisconnect) as refused:
            with _connect(client, attempt):
                pass
        assert (refused.value.code, refused.value.reason) == (
            4409,
            "CHANNEL_STATE_ILLEGAL",
        )


def test_an_expired_or_mismatched_ticket_refuses_and_frees_its_slot() -> None:
    ctx, broker, relay, clock = _setup()
    expired = _open(ctx)
    clock.now += 31
    with pytest.raises(WebSocketDisconnect) as refused:
        with _connect(_client(broker), expired["channel_id"]):
            pass
    assert refused.value.reason == "CHANNEL_STATE_ILLEGAL" and relay.opened[0].closed
    assert broker.count("person:one") == 0
    other_kind = _open(ctx)
    with pytest.raises(WebSocketDisconnect) as mismatch:
        with _connect(_client(broker), other_kind["channel_id"], kind="lsp"):
            pass
    assert mismatch.value.reason == "CHANNEL_STATE_ILLEGAL"
    # The mismatch left the ticket usable by the right kind.
    with _connect(_client(broker), other_kind["channel_id"]) as ws:
        _leave(ws, broker)
    assert relay.opened[1].closed and broker.count("person:one") == 0


async def test_unknown_kind_scope_and_host_contract_refuse_without_a_leaked_slot() -> (
    None
):
    ctx, broker, relay, _ = _setup()
    for params, code in (
        ({"workspace_id": "ws-1", "kind": "ssh"}, "CHANNEL_KIND_UNKNOWN"),
    ):
        with pytest.raises(OperationRefused) as refused:
            await run(ctx, "workspace.channel.open", params)
        assert refused.value.code == code
    only_read, broker, relay, _ = _setup(scopes=("workspace:read",))
    with pytest.raises(OperationRefused) as scope:
        await run(
            only_read,
            "workspace.channel.open",
            {"workspace_id": "ws-1", "kind": "collab"},
        )
    assert scope.value.code == "SCOPE_REQUIRED"
    record = await run(
        only_read, "workspace.channel.open", {"workspace_id": "ws-1", "kind": "watch"}
    )
    assert record["value"]["kind"] == "watch"
    wrong, broker, relay, _ = _setup(relay=FakeRelay(scope="workspace:read"))
    with pytest.raises(OperationRefused) as contract:
        await run(
            wrong,
            "workspace.channel.open",
            {"workspace_id": "ws-1", "kind": "terminal"},
        )
    assert contract.value.code == "HOST_CONTRACT_UNSUPPORTED"
    assert relay.opened[0].closed and broker.count("person:one") == 0


async def test_without_a_relay_or_transport_the_host_is_unreachable() -> None:
    ctx, *_ = _setup()
    ctx.services.pop("workspace_channel_relay")
    with pytest.raises(OperationRefused) as refused:
        await run(
            ctx, "workspace.channel.open", {"workspace_id": "ws-1", "kind": "terminal"}
        )
    assert refused.value.code == "WORKSPACE_LOCATION_UNREACHABLE"


def test_a_terminal_close_pulls_the_audit_events_into_receipts() -> None:
    class Chain:
        def __init__(self) -> None:
            self.events: list[str] = []

        async def write(self, ctx: Any, receipt: Any, event_id: str) -> None:
            self.events.append(event_id)

    chain = Chain()
    ctx, broker, relay, _ = _setup()
    ctx.services["workspace_receipts"] = chain
    ctx.services["workspace_host"].answers["workspace_audit_list"] = {
        "events": [
            {
                "kind": "terminal.close",
                "event_id": "e9",
                "principal": "person:one",
                "exit_status": 0,
            }
        ],
        "next_cursor": None,
    }
    record = _open(ctx)
    with _connect(_client(broker), record["channel_id"]) as ws:
        _leave(ws, broker)
    assert chain.events == ["e9"]


def test_a_payload_never_reaches_a_log_line(caplog: pytest.LogCaptureFixture) -> None:
    ctx, broker, relay, _ = _setup()
    record = _open(ctx)
    relay.opened[0].inbox.append(Frame(1, "TOP-SECRET-OUTPUT"))
    with caplog.at_level("DEBUG"):
        with _connect(_client(broker), record["channel_id"]) as ws:
            ws.receive_json()
            ws.send_text("TOP-SECRET-INPUT")
            time.sleep(0.05)
            _leave(ws, broker)
    assert "TOP-SECRET" not in caplog.text and record["channel_id"] not in caplog.text


async def test_the_default_revocation_reads_the_callers_revocation_registry() -> None:
    from arbora.api.ops.workspace_channels import Ticket, caller_revocation
    from arbora.security.run_authority import CALLER_REVOCATIONS

    ticket = Ticket("c" * 16, "person:rv", "tenant:rv", "ws-1", "terminal", "s", 1.0)
    assert await caller_revocation(ticket) is None
    CALLER_REVOCATIONS.revoke_caller("tenant:rv", "person:rv", "signed out")
    try:
        assert await caller_revocation(ticket) == "signed out"
    finally:
        CALLER_REVOCATIONS.restore_caller("tenant:rv", "person:rv")
