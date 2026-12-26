"""The event ingress stores an observation, starts nothing and counts each delivery."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from arbora.core import settings
from arbora.gateway import fleet_events
from arbora.gateway.state import EventRates

pytestmark = pytest.mark.spec("ARBORA-OPS-R036.10")

_EVENT = {"alerts": [{"status": "firing", "labels": {"alertname": "disk"}}]}


class _Counted:
    def __init__(self) -> None:
        self.statuses: list[str] = []

    def labels(self, status: str) -> _Counted:
        self.statuses.append(status)
        return self

    def inc(self) -> None:
        """One delivery more; ``labels`` holds which."""


@pytest.fixture
def ingress(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, list[Any], _Counted]:
    stored: list[Any] = []
    counted = _Counted()
    config = SimpleNamespace(fleet_events_token_ref="x", max_upload_size=10_000)
    gateway = SimpleNamespace(event_rates=EventRates())
    monkeypatch.setattr(settings, "ArboraConfig", lambda: config)
    monkeypatch.setattr(fleet_events, "_resolve_webhook_secret", lambda _cfg: "right")
    monkeypatch.setattr(fleet_events, "gateway_of", lambda _request: gateway)
    monkeypatch.setattr(fleet_events, "_get_engine", lambda _request: object())
    monkeypatch.setattr(
        fleet_events, "create_record", lambda *record: stored.append(record)
    )
    monkeypatch.setattr(fleet_events, "FLEET_EVENT_DELIVERIES", counted)
    route = Route("/events", fleet_events.fleet_events_receive, methods=["POST"])
    return TestClient(Starlette(routes=[route])), stored, counted


def test_a_delivery_is_stored_or_refused_and_always_counted(
    ingress: tuple[TestClient, list[Any], _Counted],
) -> None:
    client, stored, counted = ingress
    refused = client.post(
        "/events", json=_EVENT, headers={"x-fleet-events-token": "wrong"}
    )
    assert refused.status_code == 401 and stored == []

    taken = client.post(
        "/events", json=_EVENT, headers={"x-fleet-events-token": "right"}
    )
    assert taken.status_code == 200 and len(stored) == 1
    assert "job_id" not in taken.json()["events"][0]
    assert counted.statuses == ["401", "200"]
