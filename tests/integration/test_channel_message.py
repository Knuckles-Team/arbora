"""One approved message leaves once, to the channel that was chosen (ARBORA-MESSAGING-R010).

A served arbora on a real engine; the channel adapter talks to a local double of the Bot
API, so no message leaves the host.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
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
    _free_port,
    pytestmark,
)
from tests.test_real_boot_governance import PERSON_ROLES, Door

__all__ = ["pytestmark"]

MESSAGE = {"platform": "telegram", "channel_id": "777", "text": "the build is ready"}
BOT_TOKEN = "123456:boot-test-token"  # nosec B105 - a fake token for the double


class _FakeBotApi(http.server.ThreadingHTTPServer):
    """Answers the Bot API methods the adapter calls and records sends."""

    def __init__(self, port: int) -> None:
        self.sent: list[dict[str, Any]] = []
        super().__init__(("127.0.0.1", port), _BotApiHandler)


class _BotApiHandler(http.server.BaseHTTPRequestHandler):
    server: _FakeBotApi

    def log_message(self, *_: Any) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode() if length else ""
        method = self.path.rsplit("/", 1)[-1]
        if method == "getMe":
            result: Any = {
                "id": 123456,
                "is_bot": True,
                "first_name": "boot",
                "username": "boot_bot",
            }
        elif method == "sendMessage":
            fields = _form_or_json(raw, self.headers.get("Content-Type", ""))
            self.server.sent.append(fields)
            result = {
                "message_id": len(self.server.sent),
                "date": 0,
                "chat": {"id": int(fields["chat_id"]), "type": "private"},
                "text": fields.get("text", ""),
            }
        else:
            result = True
        body = json.dumps({"ok": True, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _form_or_json(raw: str, content_type: str) -> dict[str, Any]:
    if "json" in content_type:
        return dict(json.loads(raw or "{}"))
    from urllib.parse import parse_qsl

    return dict(parse_qsl(raw))


@pytest.fixture(scope="module")
def bot_api() -> Iterator[_FakeBotApi]:
    server = _FakeBotApi(_free_port())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def doors(bot_api: _FakeBotApi) -> Iterator[dict[str, Door]]:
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
    bot_api: _FakeBotApi,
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
