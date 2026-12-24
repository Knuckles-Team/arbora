"""One approved message leaves once, to the channel that was chosen (ARBORA-MESSAGING-R010).

A served arbora on a real engine; the channel adapter talks to a local double of the Bot
API, so no message leaves the host.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.test_real_boot import (
    TENANT,
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_governance import PERSON_ROLES, Door
from tests.test_real_boot_messaging import (  # noqa: F401
    BOT_TOKEN,
    _FakeBotApi,
    bot_api,
)

__all__ = ["pytestmark"]

MESSAGE = {"platform": "telegram", "channel_id": "777", "text": "the build is ready"}


@pytest.fixture(scope="module")
def doors(bot_api: _FakeBotApi) -> Iterator[dict[str, Door]]:  # noqa: F811
    host, port = str(bot_api.server_address[0]), int(bot_api.server_address[1])
    held: dict[str, Any] = {}

    async def prepare(value: dict[str, Any]) -> None:
        runtime = Runtime(value)
        await _prepare(runtime, value["signer_key"])
        await enter_people(runtime, OWNER)

    def two_people(value: dict[str, Any]) -> None:
        held["issuer"] = value["issuer"]
        asyncio.run(prepare(value))

    with _booted_stack(
        before_serve=two_people,
        signer_grants=(f"tenant:{TENANT}",),
        extra_env={"TELEGRAM_BOT_TOKEN": BOT_TOKEN},
        extra_config={
            "TELEGRAM_API_BASE_URL": f"http://{host}:{port}/bot",
            "MESSAGING_DEFAULT_PLATFORM": "telegram",
            "MESSAGING_DEFAULT_CHANNEL": "4242",
            "MESSAGING_CHANNELS": "telegram:777",
        },
    ) as stack:

        def person(name: str) -> Door:
            token = held["issuer"].token
            return Door(stack, lambda: token(name, roles=PERSON_ROLES))

        yield {"asks": person(AGENT), "decides": person(OWNER)}


def _once() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


@pytest.mark.spec("ARBORA-MESSAGING-R010")
def test_one_approved_message_reaches_the_chosen_channel(
    doors: dict[str, Door],
    bot_api: _FakeBotApi,  # noqa: F811
) -> None:
    asks, decides = doors["asks"], doors["decides"]
    offered = asks.answer("messaging.channels.list", {})["channels"]
    assert [row["channel_id"] for row in offered] == ["4242", "777"]

    foreign = asks.post("messaging.send", {**MESSAGE, "channel_id": "666"}, **_once())
    assert foreign.json()["error"]["code"] == "INVALID_ARGUMENT", foreign.text
    assert "CHANNEL_NOT_CONFIGURED" in foreign.text

    preview = asks.post("messaging.send", MESSAGE, **_once()).json()["error"]
    assert preview["code"] == "CONFIRMATION_REQUIRED", preview
    plan = {"Arbora-Plan-Ref": preview["details"]["plan_ref"]}
    waiting = asks.post("messaging.send", MESSAGE, **plan, **_once()).json()["error"]
    assert waiting["code"] == "APPROVAL_REQUIRED", waiting
    assert bot_api.sent == []

    listed = decides.answer("approvals.list", {})["items"]
    [item] = [row for row in listed if row["action_class"] == "messaging.send"]
    decision = {
        "approval_id": item["approval_id"],
        "plan_digest": item["plan_digest"],
        "decision": "approved",
        "reason": "checked",
    }
    decides.answer("approvals.decide", decision, **_once())

    sent = asks.answer("messaging.send", MESSAGE, **plan, **_once())
    assert (sent["delivered"], sent["channel_id"]) == (True, "777")
    asks.post("messaging.send", MESSAGE, **plan, **_once())
    assert [(m["chat_id"], m["text"]) for m in bot_api.sent] == [(777, MESSAGE["text"])]
