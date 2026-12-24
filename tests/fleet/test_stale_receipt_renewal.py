"""A restart past the receipt age bound asks the engine for a fresh receipt (ARBORA-FLEET-R027.10).

The publication gate refuses a receipt older than the bound, as it must for a
withdrawn catalog. An unchanged pack imports nothing, so onboarding attests it again
once per stale receipt; the engine alone issues the receipt.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest

from arbora.api.domain.fleet.catalog_reader import receipt_max_age_ms
from arbora.fleet.onboarding import FleetOnboarding
from arbora.security.session import use_session
from tests._eg_fakes import service_session

MAX_AGE = receipt_max_age_ms()
NOW = 10_000_000_000
SESSION = service_session("t", "g")


def _onboarding(
    monkeypatch: pytest.MonkeyPatch, issued_at_ms: int | None
) -> tuple[FleetOnboarding, list[dict[str, Any]]]:
    attests: list[dict[str, Any]] = []

    async def read_receipt(client: Any, request: Any, graph: Any) -> Any:
        return (
            None if issued_at_ms is None else SimpleNamespace(issued_at_ms=issued_at_ms)
        )

    async def attest(*args: Any, **kwargs: Any) -> Any:
        attests.append(kwargs)

    monkeypatch.setattr(
        "medulla.generated.storage.send_connector_pack_catalog_reconciliation_receipt",
        read_receipt,
    )
    monkeypatch.setattr(
        "arbora.semantic_provisioning.attest_self_served_catalog", attest
    )
    graph_compute = SimpleNamespace(
        for_graph=lambda _graph: SimpleNamespace(async_client=object())
    )
    onboarding = FleetOnboarding(
        engine=SimpleNamespace(graph_compute=graph_compute),
        session=SESSION,
        declarations=cast(Any, None),
        action_policies=cast(Any, None),
        clock=lambda: NOW / 1000,
    )
    return onboarding, attests


def _run(onboarding: FleetOnboarding) -> bool:
    async def go() -> bool:
        with use_session(SESSION):
            return await onboarding.renew_stale_receipt(object())

    return asyncio.run(go())


@pytest.mark.spec("ARBORA-FLEET-R027.10")
def test_a_receipt_past_the_age_bound_is_renewed_by_an_attest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issued = NOW - MAX_AGE - 1
    onboarding, attests = _onboarding(monkeypatch, issued)
    assert _run(onboarding) is True
    assert [a["renews_receipt_issued_at_ms"] for a in attests] == [issued]


@pytest.mark.spec("ARBORA-FLEET-R027.10")
def test_a_fresh_receipt_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    onboarding, attests = _onboarding(monkeypatch, NOW - MAX_AGE + 1_000)
    assert _run(onboarding) is False
    assert attests == []


@pytest.mark.spec("ARBORA-FLEET-R027.10")
def test_no_receipt_is_attested(monkeypatch: pytest.MonkeyPatch) -> None:
    onboarding, attests = _onboarding(monkeypatch, None)
    assert _run(onboarding) is True
    assert attests[0]["renews_receipt_issued_at_ms"] == 0


@pytest.mark.parametrize("unchanged", [True, False])
@pytest.mark.spec("ARBORA-FLEET-R027.11")
def test_only_unchanged_own_content_renews_the_receipt_at_start(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, unchanged: bool
) -> None:
    from scion_sdk.ports.errors import MalformedArtifactError

    from arbora.mcp_server import receipt_renewal

    _, attests = _onboarding(monkeypatch, None)

    # The seed of own-a is not built, and that stops only own-a.
    build = AsyncMock(
        side_effect=[
            MalformedArtifactError("own-a: seed not built"),
            SimpleNamespace(connector="own-b"),
        ]
    )

    async def is_unchanged(_self: Any, endpoint: Any, _pack: Any) -> bool:
        return unchanged and endpoint.name == "own-b"

    async def endpoints(_self: Any, names: Any, url: str) -> dict[str, str]:
        return dict.fromkeys(names, url)

    leases: list[dict[str, str]] = []

    async def renew(_self: Any, targets: dict[str, str]) -> tuple[str, ...]:
        leases.append(targets)
        return tuple(targets)

    monkeypatch.setattr("scion_sdk.artifacts.pack.build_connector_content_pack", build)
    monkeypatch.setattr(
        receipt_renewal,
        "default_content_providers",
        lambda: (lambda: "own-a", lambda: "own-b"),
    )
    monkeypatch.setattr(FleetOnboarding, "pack_unchanged", is_unchanged)
    monkeypatch.setattr(FleetOnboarding, "self_endpoints", endpoints)
    monkeypatch.setattr(FleetOnboarding, "renew", renew)
    view = SimpleNamespace(async_client=object())
    engine = SimpleNamespace(
        graph_compute=SimpleNamespace(for_graph=lambda _graph: view)
    )

    async def go() -> bool:
        with use_session(SESSION):
            return await receipt_renewal.renew_receipt_from_own_content(
                engine=engine,
                session=SESSION,
                declarations=None,
                action_policies=None,
                served_url="http://127.0.0.1:9/mcp",
            )

    assert asyncio.run(go()) is unchanged
    assert "own-a: seed not built" in caplog.text
    assert leases == ([{"own-b": "http://127.0.0.1:9/mcp"}] if unchanged else [])
    assert [a["pack"].connector for a in attests] == (["own-b"] if unchanged else [])
