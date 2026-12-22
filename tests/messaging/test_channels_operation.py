"""The configured channels and a message to one of them (ARBORA-MESSAGING-R010)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.approval_rules import default_rules
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import validate_params
from arbora.api.ops import messaging_channels as channels
from arbora.api.registry import Effect
from arbora.messaging.service import MessagingService
from arbora.security.operation_result import OpError
from tests.messaging.test_alert_operation import (  # noqa: F401
    _Backend,
    _context,
    telegram,
)

pytestmark = pytest.mark.spec("ARBORA-MESSAGING-R010")


@pytest.fixture(autouse=True)
def configured(telegram: _Backend, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("MESSAGING_CHANNELS", "telegram:7, discord:room:9 ,telegram:42,")


def test_the_operator_names_the_channels() -> None:
    # The default channel is first and counts once; a channel id may hold a colon.
    assert channels.configured_channels() == (
        ("telegram", "42"),
        ("telegram", "7"),
        ("discord", "room:9"),
    )


async def test_the_list_marks_the_default_and_the_last_used_channel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = MessagingService.instance()
    monkeypatch.setattr(service, "_last_channel", lambda _user: ("telegram", "7"))
    answer = await channels.handle_channels_list(_context(), {}, None)  # type: ignore[arg-type]
    marks = [
        (row["channel_id"], row["default"], row["last_active"])
        for row in answer["channels"]
    ]
    assert marks == [("42", True, False), ("7", False, True), ("room:9", False, False)]


async def test_a_message_goes_to_the_chosen_channel(telegram: _Backend) -> None:  # noqa: F811
    message = {"platform": "telegram", "channel_id": "7", "text": "hello"}
    answer = await channels.handle_message_send(_context(), message, None)  # type: ignore[arg-type]
    assert answer["delivered"] is True
    assert telegram.sent == [("7", "hello")]


async def test_another_channel_is_refused_before_anyone_is_asked(
    telegram: _Backend,  # noqa: F811
) -> None:
    message = {"platform": "telegram", "channel_id": "666", "text": "hello"}
    [send] = [op for op in channels.operations() if op.id == "messaging.send"]
    refusal = validate_params(send, message, None)
    assert isinstance(refusal, OpError)
    assert refusal.code == "INVALID_ARGUMENT"
    assert refusal.details["reason"] == channels.NOT_CONFIGURED
    # Also when the operator took the channel away after the approval.
    with pytest.raises(OperationRefused) as refused:
        await channels.handle_message_send(_context(), message, None)  # type: ignore[arg-type]
    assert refused.value.details == {"reason": channels.NOT_CONFIGURED}
    assert telegram.sent == []


def test_each_message_needs_a_persons_approval() -> None:
    send = {op.id: op for op in channels.operations()}["messaging.send"]
    assert send.effect is Effect.DESTRUCTIVE
    [(_, rule)] = default_rules("t", [send])
    assert rule["approvalQuorum"] == 1
