"""Boot a real ``arbora`` process and deliver an alert to a faked Telegram API.

ARBORA-MESSAGING-R008: a monitoring source posts the alert-bridge's
``{"text": ...}`` body to ``POST /api/v1/messaging/alert`` with a bearer. The
served process admits it through the normal invoke pipeline and sends it with
the Telegram channel adapter. The adapter talks to a local Bot API double
(``TELEGRAM_API_BASE_URL``), so no message leaves the host.

ARBORA-OPS-R867.3: the webhook runs under a standing authorization, and the real
engine closes the audit reservation of such a call.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_real_boot import (
    AUDIENCE,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    _free_port,
    pytestmark,
)

__all__ = ["pytestmark"]

BOT_TOKEN = "123456:boot-test-token"  # nosec B105 - a fake token for the double
CHAT_ID = "4242"
#: The alerting service, which has a standing permission of its own.
GRANT = {
    "id": "boot-monitoring-alert",
    "op": "messaging.alert",
    "principal": PROCESS_SUBJECT,
}


def _write_grants(config_dir: Path, rows: list[dict[str, str]]) -> None:
    (config_dir / "standing_authorizations.json").write_text(
        json.dumps({"authorizations": rows}), encoding="utf-8"
    )


async def _alert_audit(stack: dict[str, Any]) -> list[dict[str, str]]:
    """The fields of each engine audit record of ``messaging.alert``, oldest first."""
    from medulla import MedullaClient

    roles = [*ROLES, "audit:operator"]
    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=TENANT_GRAPH,
        verified_context={
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": roles,
            "scopes": roles,
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    )
    try:
        page = await client.admin.audit_list(chain="graph", op="messaging.alert")
    finally:
        await client.close()
    return [
        dict(
            part.split("=", 1)
            for part in record["event_line"].split("|")
            if "=" in part
        )
        for record in page["records"]
    ]


def _post_alert(stack: dict[str, Any], text: str, key: str) -> Any:
    import httpx

    return httpx.post(
        f"{stack['base_url']}/api/v1/messaging/alert",
        json={"text": text},
        headers={
            "Authorization": f"Bearer {stack['service_token']}",
            "Idempotency-Key": key,
        },
        timeout=60,
    )


class _FakeBotApi(http.server.ThreadingHTTPServer):
    """Answers the Bot API methods the adapter calls and records sends."""

    def __init__(self, port: int) -> None:
        self.sent: list[dict[str, Any]] = []
        super().__init__(("127.0.0.1", port), _BotApiHandler)


class _BotApiHandler(http.server.BaseHTTPRequestHandler):
    server: _FakeBotApi

    def log_message(self, *_: Any) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802 - the stdlib handler name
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
def stack(bot_api: _FakeBotApi) -> Iterator[dict[str, Any]]:
    host, port = str(bot_api.server_address[0]), int(bot_api.server_address[1])

    config_dirs: list[Path] = []

    def grant_the_webhook(setup: dict[str, Any]) -> None:
        # The provisioning step of ARBORA-OPS-R867.3: one operation, one declared caller.
        config_dirs.append(setup["config_dir"])
        _write_grants(setup["config_dir"], [GRANT])

    with _booted_stack(
        before_serve=grant_the_webhook,
        extra_env={"TELEGRAM_BOT_TOKEN": BOT_TOKEN},
        extra_config={
            "TELEGRAM_API_BASE_URL": f"http://{host}:{port}/bot",
            "MESSAGING_DEFAULT_PLATFORM": "telegram",
            "MESSAGING_DEFAULT_CHANNEL": CHAT_ID,
        },
    ) as booted:
        booted["config_dir"] = config_dirs[0]
        yield booted


@pytest.mark.spec("ARBORA-MESSAGING-R008")
def test_an_admitted_alert_reaches_the_telegram_double(
    stack: dict[str, Any], bot_api: _FakeBotApi
) -> None:
    import httpx

    url = f"{stack['base_url']}/api/v1/messaging/alert"
    anonymous = httpx.post(url, json={"text": "x"}, timeout=30)
    assert anonymous.status_code == 401, anonymous.text
    assert bot_api.sent == []

    response = httpx.post(
        url,
        json={"text": "[firing] boot alert"},
        headers={
            "Authorization": f"Bearer {stack['service_token']}",
            # A write: the caller names its retry identity.
            "Idempotency-Key": "boot-alert-1",
        },
        timeout=60,
    )
    assert response.status_code == 200, f"{response.text}\n{stack['logs']()}"
    result = response.json()["result"]
    assert result["delivered"] is True
    assert result["channel_id"] == CHAT_ID
    # The Bot API adapter sends the chat as the integer the Bot HTTP API takes
    # (tests/messaging/test_telegram_backend.py binds the same wire form).
    assert [(m["chat_id"], m["text"]) for m in bot_api.sent] == [
        (int(CHAT_ID), "[firing] boot alert")
    ]


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_a_granted_alert_runs_once_and_closes_its_audit_record(
    stack: dict[str, Any], bot_api: _FakeBotApi
) -> None:
    sent, audited = len(bot_api.sent), len(asyncio.run(_alert_audit(stack)))
    for _ in range(2):  # the same key again answers the recorded result
        response = _post_alert(stack, "[firing] granted", "boot-alert-granted")
        assert response.status_code == 200, f"{response.text}\n{stack['logs']()}"
    assert [m["text"] for m in bot_api.sent[sent:]] == ["[firing] granted"]
    records = asyncio.run(_alert_audit(stack))[audited:]
    assert [record["status"] for record in records] == ["reserved", "ok"]


@pytest.mark.spec("ARBORA-OPS-R867.3")
@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{**GRANT, "principal": "someone-else"}],
        [GRANT, {**GRANT, "op": "fleet.call"}],
    ],
    ids=["removed", "another caller", "invalid file"],
)
def test_an_alert_without_a_valid_grant_sends_nothing_and_leaves_no_open_record(
    stack: dict[str, Any],
    bot_api: _FakeBotApi,
    rows: list[dict[str, str]],
    request: pytest.FixtureRequest,
) -> None:
    # One key per case: a key that already named another text is a conflict.
    key = f"boot-refused-{request.node.callspec.id.replace(' ', '-')}"
    sent, audited = len(bot_api.sent), asyncio.run(_alert_audit(stack))
    _write_grants(stack["config_dir"], rows)
    try:
        refused = _post_alert(stack, "[firing] refused", key)
    finally:
        _write_grants(stack["config_dir"], [GRANT])
    assert refused.json()["error"]["code"] == "CONFIRMATION_REQUIRED", refused.text
    assert len(bot_api.sent) == sent
    assert asyncio.run(_alert_audit(stack)) == audited
    # The restored grant counts again at the next call, under the same key.
    again = _post_alert(stack, "[firing] refused", key)
    assert again.status_code == 200, f"{again.text}\n{stack['logs']()}"
    assert len(bot_api.sent) == sent + 1
