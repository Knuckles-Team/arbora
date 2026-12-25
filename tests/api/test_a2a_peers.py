"""A peer's tenant on the peer list and on hand-off events (ARBORA-OPS-R975)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from arbora.api.ops import a2a_peers
from arbora.api.registry import OpSpec
from arbora.observer import emit as observer
from arbora.security.session import use_session
from tests.a2a.test_event_log import ITEM, _claim, _draft, _engine, _log
from tests.a2a.test_operation_bridge import session

# The peer handlers never read the spec; the served path hands them none.
_NO_OP = cast(OpSpec, None)


def _context(registry: a2a_peers.PeerRegistry) -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant-a", principal="person:a"),
        services={"a2a_peers": registry},
        idempotency_key="key-1",
    )


def _drain() -> list[observer.ObserverEvent]:
    queue = observer.events()
    out: list[observer.ObserverEvent] = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


@pytest.mark.spec("ARBORA-OPS-R975")
def test_peer_list_and_handoff_event_carry_peer_tenant(tmp_path: Path) -> None:
    registry = a2a_peers.PeerRegistry(lambda: tmp_path / "a2a_peers.yml")
    context = _context(registry)

    def register(name: str, **extra: Any) -> None:
        params = {
            "name": name,
            "endpoint": "https://hub.example.org/a2a",
            "card_digest": "a" * 64,
            "credential_ref": "openbao:kv/tenants/tenant-a/hub#TOKEN",
            **extra,
        }
        asyncio.run(a2a_peers.handle_peer_register(context, params, _NO_OP))

    register("known", tenant_id="tenant-b")
    register("unknown")
    peers = asyncio.run(a2a_peers.handle_peer_list(context, {}, _NO_OP))["value"][
        "peers"
    ]
    assert {p["name"]: p["tenant_id"] for p in peers} == {
        "known": "tenant-b",
        "unknown": None,
    }

    _drain()
    engine = _engine()
    claim = _claim(engine)
    log = _log(engine)

    async def publish() -> None:
        await log.publish(
            ITEM,
            _draft("submitted"),
            claim=claim,
            metadata={a2a_peers_key(): "tenant-b"},
        )

    with use_session(session(frozenset({"kg:read", "kg:write"}))):
        asyncio.run(publish())
    (event,) = _drain()
    attrs = dict(event.attrs)
    assert attrs["peer_tenant"] == "tenant-b"
    assert (
        event.tenant != attrs["peer_tenant"]
    )  # cross-tenant: set and not the caller's


def a2a_peers_key() -> str:
    from arbora.a2a.event_log import PEER_TENANT_KEY

    return PEER_TENANT_KEY
