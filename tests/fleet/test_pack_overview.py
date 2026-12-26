"""One answer of the engine compares the whole fleet at a start (ARBORA-FLEET-R041.28)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from scion_sdk.artifacts.delivered_pack import content_digest

from arbora.fleet.onboarding_pass import onboard_fleet
from arbora.fleet.pack_overview import PackOverview
from arbora.fleet.pack_projection import projection_of
from tests.fleet.test_fleet_onboarding import (
    _FAR_FUTURE_LEASE_MS,
    ALPHA,
    BETA,
    _onboarding,
    _RecordingSink,
    _run_in_session,
    _served_pack,
    eg,
)

__all__ = ["eg"]

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.28")


def _row(name: str, digest: str, **more: Any) -> dict[str, Any]:
    held = {
        "binding_revision": 1,
        "pack_digest": "7" * 64,  # covers the binding, so no pack states it
        "content_digest": digest,
        "approved": True,
        "projection": {"projection": "applied", "graph": "g", "graph_version": 1},
        "catalog": "written",
        "server_package_version": "1.0.0",
    }
    return {"connector": name, "held": held | more}


def _page(*rows: Any, **more: Any) -> dict[str, Any]:
    return {"schema_version": 1, "tenant_id": "t", "connectors": list(rows)} | more


class _Client:
    def __init__(self, *pages: Any) -> None:
        self.pages = list(pages)
        self.asked: list[Any] = []

    async def _send(self, method: str, params: Any, graph: str) -> Any:
        self.asked.append((method, params["op"]["request"].get("after"), graph))
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page


async def test_the_pages_are_read_once_and_each_row_is_used_once() -> None:
    client = _Client(
        _page(_row("a", "1" * 64), next="a"),
        _page({"connector": "b"}, _row("c", "2" * 64, approved=False)),
    )
    overview = PackOverview()
    assert await overview.take("a") is None  # nobody asked yet
    overview.ask(client, "t", "g")
    taken: list[Any] = await asyncio.gather(*map(overview.take, "abcd"))
    first, unread, hidden, none = taken
    assert first.head.content_digest == "1" * 64 and none is None
    assert projection_of(first).state == "applied"
    assert unread.head is None and projection_of(unread).state == "none"
    assert hidden.head.content_digest == "2" * 64 and not hidden.approved
    assert await overview.take("a") is None, "after a write the state is read again"
    assert client.asked == [("ConnectorPack", None, "g"), ("ConnectorPack", "a", "g")]


async def test_without_the_answer_each_connector_is_read_alone() -> None:
    overview = PackOverview()
    overview.ask(_Client(ConnectionError("gone")), "t", "g")
    assert await asyncio.gather(*map(overview.take, "ab")) == [None, None]
    overview.close()


@pytest.mark.parametrize("approved", [True, False])
def test_an_unchanged_fleet_is_compared_with_one_read(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, approved: bool
) -> None:
    engine = request.getfixturevalue("eg")
    digests = {
        each.name: content_digest(asyncio.run(_served_pack(each)))
        for each in (ALPHA, BETA)
    }
    engine.leases |= dict.fromkeys(digests, _FAR_FUTURE_LEASE_MS)
    asked: list[str] = []

    def overview(_params: Any, _key: Any) -> Any:
        asked.append("overview")
        rows = [_row(ALPHA.name, digests[ALPHA.name], approved=approved)]
        rows.append(_row(BETA.name, digests[BETA.name]))
        return _page(*rows)

    status = engine._on_status

    def single(params: Any, key: Any) -> Any:
        asked.append(params["op"]["request"]["connector"])
        return status(params, key)

    monkeypatch.setattr(engine, "_on_overview", overview, raising=False)
    monkeypatch.setattr(engine, "_on_status", single)
    onboarding = _onboarding(engine)
    report = _run_in_session(onboard_fleet(onboarding, (ALPHA, BETA)))
    sent = [] if approved else [ALPHA.name]  # nobody could import it any more
    assert report.failed == {} and report.onboarded == sent and engine.attested == sent
    assert [name for name, _ in _RecordingSink.imported] == sent
    # Only what was sent is read again.
    assert asked[0] == "overview" and set(asked[1:]) == set(sent)
    for name in digests.keys() - set(sent):
        deployed: Any = onboarding.declarations.deployed_pack(name)
        assert deployed.pack_digest == "7" * 64
