"""A message goes out through a chat connector once a person approved the call.

Arbora offers no tool of its own that sends a message for somebody. A service asks for the
connector's send tool with ``fleet.call``, one person approves this call, and the chat
receives the message once (ARBORA-OPS-R918.28).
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
from tests.test_real_boot import CONNECTOR, ROLES, TENANT, _booted_stack, pytestmark
from tests.test_real_boot_governance import PERSON_ROLES, Door

__all__ = ["pytestmark"]

TEXT = "the report is ready"
#: The role that the provider gives to the service.
SENDS = "sends-reports"


class _Chat(http.server.BaseHTTPRequestHandler):
    """A chat that keeps what it received."""

    received: list[str] = []

    def log_message(self, *_: Any) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802 - the stdlib handler name
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.received.append(json.loads(body)["text"])
        self.send_response(204)
        self.end_headers()


@pytest.fixture(scope="module")
def chat_url() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def doors() -> Iterator[dict[str, Door]]:
    held: dict[str, Any] = {}

    async def people(value: dict[str, Any]) -> None:
        runtime = Runtime(value)
        await _prepare(runtime, value["signer_key"])
        await enter_people(runtime, OWNER)

    def before_serve(value: dict[str, Any]) -> None:
        held["issuer"] = value["issuer"]
        # "everybody" means every person, so the operator names a role of the service.
        fleet = value["config_dir"] / "mcp_config.json"
        document = json.loads(fleet.read_text())
        lists = {"readers": [f"idm:{SENDS}"], "writers": [f"idm:{SENDS}"]}
        document["mcpServers"][CONNECTOR].update(lists)
        fleet.write_text(json.dumps(document))
        asyncio.run(people(value))

    with _booted_stack(
        before_serve=before_serve, signer_grants=(f"tenant:{TENANT}",)
    ) as stack:
        issuer = held["issuer"]
        yield {
            "service": Door(
                stack,
                lambda: issuer.token(
                    AGENT, email=False, roles=(*ROLES, SENDS), client=AGENT
                ),
            ),
            "person": Door(stack, lambda: issuer.token(OWNER, roles=PERSON_ROLES)),
        }


def _error(answer: Any, code: str) -> dict[str, Any]:
    error = answer.json().get("error") or {}
    assert error.get("code") == code, answer.text
    return dict(error["details"])


def _planned(
    door: Door, op_id: str, params: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """The body and headers that repeat a write under the plan its first call answers."""
    key = {"Idempotency-Key": uuid.uuid4().hex}
    asked = _error(door.post(op_id, params, **key), "CONFIRMATION_REQUIRED")
    if "plan_ref" not in asked:  # this operation plans only when it is asked to
        params = {**params, "require_plan": True}
        asked = _error(door.post(op_id, params), "CONFIRMATION_REQUIRED")
    return params, {**key, "arbora-plan-ref": asked["plan_ref"]}


@pytest.mark.spec("ARBORA-OPS-R918.28")
def test_a_connector_sends_a_message_after_one_approval(
    doors: dict[str, Door], chat_url: str
) -> None:
    call = {
        "server": CONNECTOR,
        "tool": "send_message",
        "arguments": {"chat_url": chat_url, "text": TEXT},
    }
    service, person = doors["service"], doors["person"]

    call, planned = _planned(service, "fleet.call", call)
    waits = _error(service.post("fleet.call", call, **planned), "APPROVAL_REQUIRED")
    assert _Chat.received == [], "nothing is sent before the decision"

    item = person.answer("approvals.get", {"approval_id": waits["approval_id"]})["item"]
    decision = {
        "approval_id": waits["approval_id"],
        "decision": "approved",
        "plan_digest": item["plan_digest"],
        "reason": "the report may go out",
    }
    key = {"Idempotency-Key": uuid.uuid4().hex}
    decided = person.answer("approvals.decide", decision, **key)
    assert decided["changed"] is True

    sent = service.post("fleet.call", call, **planned)
    assert sent.status_code == 200 and sent.json()["ok"] is True, sent.text
    assert _Chat.received == [TEXT]
    service.post("fleet.call", call, **planned)
    assert _Chat.received == [TEXT], "one approval sends one message"
