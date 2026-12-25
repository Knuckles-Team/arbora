"""Alerts that go to no chat, the delivery of a message, and the channel gateway admission.

ARBORA-MESSAGING-R007 (served channel gateway), ARBORA-MESSAGING-R008 (an alert is kept as
an event) and ARBORA-MESSAGING-R010 (one approved message to one channel).
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import messaging as messages
from arbora.core.settings import RuntimeConfig
from arbora.messaging.models import InboundEvent, SendResult
from tests._eg_fakes import service_session
from tests._fleet_door import with_fleet_door


class _Backend:
    id = "telegram"
    is_connected = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def send_message(self, channel_id: str, text: str, **_: Any) -> SendResult:
        self.sent.append((channel_id, text))
        return SendResult(
            success=True, message_id="7", platform="telegram", channel_id=channel_id
        )


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Backend]:
    from arbora.messaging.host_ports import bind_host_ports, reset_host_ports
    from arbora.messaging.service import MessagingService

    backend = _Backend()
    service = MessagingService.instance()
    monkeypatch.setitem(service._backends, "telegram", backend)
    monkeypatch.setenv("MESSAGING_DEFAULT_PLATFORM", "telegram")
    monkeypatch.setenv("MESSAGING_DEFAULT_CHANNEL", "42")
    bind_host_ports(
        action_gate=lambda request, engine: SimpleNamespace(
            allowed=True, decision="allow", reason="test"
        )
    )
    yield backend
    reset_host_ports()


_SESSION = service_session("tenant-a", "tenant-a")


def _context(**services: Any) -> SimpleNamespace:
    return SimpleNamespace(
        caller=SimpleNamespace(
            effective_scopes=frozenset({"kg:write", "mcp:delegate"}),
            session=_SESSION,
        ),
        services=services,
        service_identity=False,
        owner=None,
        registry_digest="d",
        fleet_decision=None,
    )


def _alert_request(body: Any) -> Any:
    async def answer() -> Any:
        return body

    return SimpleNamespace(
        headers={"Authorization": "Bearer expected"},
        app={"alert_intake_token": "expected"},
        json=answer,
    )


def _drained(events: Any) -> list[Any]:
    """What waits in the queue; other tests of the process leave events there."""
    return [events.get_nowait() for _ in range(events.qsize())]


ALERTS = {"alerts": [{"status": "firing", "labels": {"alertname": "NodeDown"}}]}


@pytest.mark.spec("ARBORA-MESSAGING-R008")
@pytest.mark.parametrize("body", [ALERTS, {"text": "disk full"}, "disk full"])
async def test_an_alert_is_kept_as_an_event_and_sent_to_no_chat(
    telegram: _Backend, body: Any
) -> None:
    from arbora.messaging.alert_intake import _handle
    from arbora.observer import emit as observer

    _drained(observer.events())
    response = await _handle(_alert_request(body))
    assert response.text is not None
    assert json.loads(response.text) == {"ok": True, "events": 1}
    [kept] = _drained(observer.events())
    assert kept.kind == observer.ObserverKind.ALERT
    assert telegram.sent == []


@pytest.mark.spec("ARBORA-MESSAGING-R008")
def test_no_operation_and_no_intake_hands_an_alert_to_a_chat() -> None:
    from arbora.api.ops import get_registry
    from arbora.messaging import alert_intake

    assert "messaging.alert" not in {op.id for op in get_registry()}
    source = inspect.getsource(alert_intake)
    assert not {"send_message", "MessagingService", "deliver("} & set(
        re.findall(r"send_message|MessagingService|deliver\(", source)
    )


async def _deliver(context: Any, platform: str, channel: str, text: str) -> Any:
    return await messages.deliver(
        context, platform, channel, text, source="test", reason="test"
    )


@pytest.mark.spec("ARBORA-MESSAGING-R010")
async def test_a_message_reaches_the_telegram_channel(telegram: _Backend) -> None:
    result = await _deliver(_context(), "telegram", "42", "the build is ready")
    assert result == {
        "delivered": True,
        "platform": "telegram",
        "channel_id": "42",
        "message_id": "7",
    }
    assert telegram.sent == [("42", "the build is ready")]


@pytest.mark.spec("ARBORA-MESSAGING-R010")
async def test_a_refused_send_is_a_refusal_not_a_delivery(telegram: _Backend) -> None:
    from arbora.messaging.host_ports import bind_host_ports

    bind_host_ports(
        action_gate=lambda request, engine: SimpleNamespace(
            allowed=False, decision="deny", reason="no send scope"
        )
    )
    with pytest.raises(OperationRefused) as refused:
        await _deliver(_context(), "telegram", "42", "x")
    assert refused.value.code == "UNAVAILABLE"
    assert telegram.sent == []


def _declared() -> Any:
    """What the Mattermost connector declares (test data): its post tool and argument names."""
    from arbora.api.domain.fleet.conformance import DeployedPack
    from arbora.fleet.declarations import Declarations

    declarations = Declarations()
    declarations.remember(
        "mattermost-mcp",
        {
            "capabilities": [
                {
                    "id": "messaging.post.mattermost",
                    "tool": "mattermost_create_post",
                    "arguments": {"channel": "channel_id", "text": "message"},
                }
            ]
        },
    )
    declarations.remember_deployed("mattermost-mcp", DeployedPack(1, "a" * 64, {}))
    return declarations


class _FleetGateway:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def effect(self, op: Any, params: Any, caller: Any) -> Any:
        return SimpleNamespace(effect=op.effect, required_scopes=frozenset())

    async def call(self, caller, server, tool, arguments, **_: Any) -> Any:
        self.calls.append((server, tool, dict(arguments)))
        return self.result


@pytest.mark.spec("ARBORA-MESSAGING-R010")
async def test_a_mattermost_message_goes_through_the_fleet_connector() -> None:
    def door(gateway: _FleetGateway) -> Any:
        return with_fleet_door(
            _context(fleet_gateway=gateway, fleet_declarations=_declared())
        )

    gateway = _FleetGateway({"id": "post-9"})
    result = await _deliver(door(gateway), "mattermost", "chan-1", "backup done")
    assert result["message_id"] == "post-9"
    ((server, tool, arguments),) = gateway.calls
    assert (server, tool) == ("mattermost-mcp", "mattermost_create_post")
    # The live tool takes exactly these parameters (channel_id and message required).
    assert arguments == {"channel_id": "chan-1", "message": "backup done"}

    with pytest.raises(OperationRefused) as failure:
        await _deliver(
            door(_FleetGateway({"error": "Operation failed"})), "mattermost", "c", "x"
        )
    assert failure.value.code == "UPSTREAM_FAILED"
    with pytest.raises(OperationRefused) as unbound:
        await _deliver(_context(), "mattermost", "c", "x")
    assert unbound.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-MESSAGING-R007")
def test_the_served_network_host_owns_intake_only_on_an_explicit_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.mcp_server import composition

    monkeypatch.setattr(
        composition, "configured_platforms", lambda engine: ("telegram",)
    )
    monkeypatch.setenv("KG_DAEMON_ROLE", "client")
    monkeypatch.setenv("MESSAGING_INTAKE_PLATFORMS", "telegram")

    def plan(flag: Any, served: bool) -> bool:
        return composition.detect_composition(
            None,
            settings=RuntimeConfig(),
            messaging_intake_enabled=flag,
            served_network=served,
        ).messaging_intake_configured

    assert plan("true", True) is True
    assert plan(True, True) is True
    assert plan("false", True) is False
    assert plan(None, True) is False
    assert plan("true", False) is False
    monkeypatch.setenv("MESSAGING_INTAKE_PLATFORMS", "slack")
    assert plan("true", True) is False


@pytest.mark.spec("ARBORA-MESSAGING-R007")
def test_only_listed_senders_are_admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    from arbora.messaging.planner_handler import sender_admitted

    event = InboundEvent(platform="telegram", channel_id="5", user_id="5", content="hi")
    monkeypatch.delenv("MESSAGING_ALLOWED_SENDERS", raising=False)
    assert sender_admitted(event) is False
    monkeypatch.setenv("MESSAGING_ALLOWED_SENDERS", "mattermost:5, telegram:5")
    assert sender_admitted(event) is True
    assert sender_admitted(event.model_copy(update={"user_id": "6"})) is False
    assert sender_admitted(event.model_copy(update={"user_id": ""})) is False


@pytest.mark.spec("ARBORA-MESSAGING-R007")
async def test_an_unlisted_sender_gets_no_turn_and_no_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.messaging.host_ports import bind_host_ports, reset_host_ports
    from arbora.messaging.planner_handler import create_planner_handler

    turns: list[str] = []

    async def turn(engine: Any, text: str, *, session: Any = "") -> str:
        turns.append(text)
        return "reply"

    bind_host_ports(turn_handler=turn)
    monkeypatch.setenv("MESSAGING_ALLOWED_SENDERS", "telegram:1")
    backend = _Backend()
    try:
        handler = await create_planner_handler(None)
        await handler(
            InboundEvent(
                platform="telegram", channel_id="9", user_id="9", content="/help"
            ),
            cast(Any, backend),
        )
    finally:
        reset_host_ports()
    assert turns == []
    assert backend.sent == []


@pytest.mark.spec("ARBORA-MESSAGING-R800.1")
def test_the_registry_discovers_the_adapters_the_wheel_publishes() -> None:
    import tomllib
    from pathlib import Path

    from arbora.messaging import registry

    project = tomllib.loads(
        (Path(__file__).parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    )
    published = project["project"]["entry-points"][registry._ENTRY_POINT_GROUP]
    assert {"telegram", "mattermost"} <= set(published)
    assert registry.MessagingRegistry().is_installed("telegram")
