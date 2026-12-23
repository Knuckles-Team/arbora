"""The session inbox rides the engine's stream log (ARBORA-OPS-R994)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.ops import messaging
from arbora.identity.client_session import session_node_id
from tests import engine_wire
from tests.identity._session_fakes import caller

TENANT = "tenant:one"


def _op(op_id: str) -> Any:
    return next(op for op in messaging.operations() if op.id == op_id)


def _sessions(*ids: str) -> dict[str, bytes]:
    return {
        session_node_id(TENANT, sid): msgpack.packb(
            {"principal": "person:ada", "tenant": TENANT, "session_id": sid}
        )
        for sid in ids
    }


@pytest.mark.spec("ARBORA-OPS-R994")
async def test_send_then_read_round_trips_on_the_stream_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla.generated import METHOD_IDS

    assert {"StreamDeclare", "StreamPublish", "StreamRead"} <= METHOD_IDS
    assert not {"TopicAppend", "TopicRead"} & METHOD_IDS
    nodes = _sessions("a1", "a2")
    log: dict[str, list[tuple[int, bytes]]] = {}

    def publish(params: dict[str, Any]) -> int:
        entries = log.setdefault(params["stream"], [])
        entries.append((len(entries), params["payload"]))
        return len(entries) - 1

    def read(params: dict[str, Any]) -> list[tuple[int, bytes]]:
        entries = log.get(params["stream"], [])
        return [e for e in entries if e[0] >= params["from_offset"]][: params["max"]]

    client = engine_wire.install(
        monkeypatch,
        engine_wire.WireClient(
            {
                "GetNodePropertiesBatch": lambda p: [
                    [n, nodes[n]] for n in p["node_ids"] if n in nodes
                ],
                "StreamDeclare": lambda p: p["stream"],
                "StreamPublish": publish,
                "StreamRead": read,
            }
        ),
    )
    events: list[Any] = []

    async def audit(event: Any, _cls: Any, _caller: Any) -> None:
        events.append(event)

    async def reserve(_event: Any, _cls: Any, _caller: Any) -> str:
        return "reserved"

    ada = engine_wire.context(
        client,
        tenant=TENANT,
        principal="person:ada",
        operation_services=SimpleNamespace(audit_preflight=reserve, audit_write=audit),
        surface="http",
    )
    ada.caller = caller(engine_claims=ada.caller.engine_claims)
    sent = await messaging.handle_inbox_send(
        ada,
        {"recipient_session_id": "a2", "body": "hello"},
        _op("messaging.inbox.send"),
    )
    assert sent["value"] == {"offset": 0}
    got = await messaging.handle_inbox_read(
        ada, {"session_id": "a2"}, _op("messaging.inbox.read")
    )
    assert got["value"]["messages"] == [
        {"offset": 0, "sender": "person:ada", "body": "hello"}
    ]
    assert got["value"]["cursor"] == "1"
    again = await messaging.handle_inbox_read(
        ada, {"session_id": "a2", "cursor": "1"}, _op("messaging.inbox.read")
    )
    assert again["value"]["messages"] == []
    assert events[0]["subject_session"] == "a2"
