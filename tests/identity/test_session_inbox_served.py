"""Authenticated session inbox operations (ARBORA-IDENTITY-R026.8)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import messaging
from arbora.api.registry import OpSpec
from tests.identity._session_fakes import Engine, caller, context


def _op(op_id: str) -> OpSpec:
    return next(op for op in messaging.operations() if op.id == op_id)


@pytest.mark.spec("ARBORA-IDENTITY-R026.8")
def test_authorized_delivery_and_zero_enqueue_on_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = Engine().install(monkeypatch)
    engine.add_session("person:ada", "a1")
    engine.add_session("person:ada", "a2")
    engine.add_session("person:bob", "b1")
    ada = context(caller("person:ada"))
    send = {"recipient_session_id": "a2", "body": "hello"}
    asyncio.run(messaging.handle_inbox_send(ada, send, _op("messaging.inbox.send")))
    [entry] = ada.events
    assert (entry["principal"], entry["subject"]) == ("person:ada", "person:ada")
    assert entry["subject_session"] == "a2"
    read = asyncio.run(
        messaging.handle_inbox_read(
            ada, {"session_id": "a2"}, _op("messaging.inbox.read")
        )
    )
    assert len(read["value"]["messages"]) == 1
    before = len(engine.topics.get("inbox/tenant:one/b1", []))
    for target, code in (
        ("b1", "INBOX_SEND_DENIED"),
        ("zz", "INBOX_RECIPIENT_UNKNOWN"),
    ):
        with pytest.raises(OperationRefused) as refused:
            asyncio.run(
                messaging.handle_inbox_send(
                    ada,
                    {"recipient_session_id": target, "body": "x"},
                    _op("messaging.inbox.send"),
                )
            )
        assert refused.value.code == code
    assert len(engine.topics.get("inbox/tenant:one/b1", [])) == before == 0
    with pytest.raises(OperationRefused):  # another principal's inbox is not readable
        asyncio.run(
            messaging.handle_inbox_read(
                ada, {"session_id": "b1"}, _op("messaging.inbox.read")
            )
        )
    ids = {op.id for op in messaging.operations()}
    assert {"messaging.inbox.send", "messaging.inbox.read"} <= ids


@pytest.mark.spec("ARBORA-IDENTITY-R026.8")
def test_a_session_record_that_a_person_wrote_opens_no_inbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.ops.client_sessions import HeldRecord

    engine = Engine().install(monkeypatch)

    async def forged(_context: object, _node: str) -> HeldRecord:
        return HeldRecord({"principal": "person:ada"}, print, False)

    monkeypatch.setattr(messaging, "session_record", forged)
    ada = context(caller("person:ada"))
    for handler, params, op_id in (
        (messaging.handle_inbox_read, {"session_id": "b1"}, "messaging.inbox.read"),
        (
            messaging.handle_inbox_send,
            {"recipient_session_id": "b1", "body": "x"},
            "messaging.inbox.send",
        ),
    ):
        with pytest.raises(OperationRefused) as refused:
            asyncio.run(handler(ada, params, _op(op_id)))
        assert refused.value.code == "INBOX_RECIPIENT_UNKNOWN"
    assert not engine.topics
