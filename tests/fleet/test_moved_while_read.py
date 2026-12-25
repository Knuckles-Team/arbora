"""A release that was read at one address proves nothing about another (R041.2.2)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast

import pytest

from arbora.fleet import release_gate
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.onboarding import FleetOnboarding
from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.server_registry import ServerRegistration, install_registry_view
from tests.fleet.test_release_proof import _evidence, _Session

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.2.2")

HERE, THERE = "http://one:1/mcp", "http://one:2/mcp"


def _registration(url: str, **fields: Any) -> ServerRegistration:
    body = {
        "name": "one",
        "transport": "streamable-http",
        "url": url,
        "kind": "connector",
        **fields,
    }
    return ServerRegistration.model_validate(body)


async def _read(
    monkeypatch: pytest.MonkeyPatch,
    registered: ServerRegistration,
    meanwhile: Callable[[ConfiguredView], None] = lambda _view: None,
) -> ConfiguredView:
    """One pass reads the connector ``HERE``; ``meanwhile`` happens during the read."""
    view = ConfiguredView({})
    view.replace((registered,))
    install_registry_view(view)

    @asynccontextmanager
    async def session(_endpoint: Any, *, auth: Any) -> AsyncIterator[Any]:
        yield _Session(_evidence())
        meanwhile(view)

    async def admitted(*_: Any, **__: Any) -> dict[str, Any]:
        return {"verified": True}

    monkeypatch.setattr(release_gate, "admit_release", admitted)
    pass_of = SimpleNamespace(release_session=session, release_gate=lambda: None)
    await FleetOnboarding._verified_release(
        cast(Any, pass_of), FleetEndpoint("one", HERE), auth=None
    )
    return view


async def test_a_connector_that_stays_is_proven(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = await _read(monkeypatch, _registration(HERE))
    assert view.proven_evidence("one") == _evidence()


@pytest.mark.parametrize(
    "moved",
    [
        _registration(THERE),
        _registration(HERE, allowed_private_hosts=["one"]),
    ],
    ids=["another address", "another way to the same address"],
)
async def test_a_connector_that_moved_meanwhile_is_not_proven(
    monkeypatch: pytest.MonkeyPatch, moved: ServerRegistration
) -> None:
    view = await _read(
        monkeypatch, _registration(HERE), lambda view: view.replace((moved,))
    )
    assert view.proven_evidence("one") == ""
    assert "one" not in view.served


async def test_a_connector_that_moved_before_the_read_is_not_proven(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pass still holds the address from before."""
    view = await _read(monkeypatch, _registration(THERE))
    assert view.proven_evidence("one") == ""


async def test_a_connector_that_was_removed_meanwhile_is_not_proven(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = await _read(monkeypatch, _registration(HERE), lambda view: view.replace(()))
    assert view.proven_evidence("one") == ""
