"""Peer tenant on ``a2a.peer.list`` and handoff events (ARBORA-OPS-R975)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from arbora.a2a.event_log import A2AEventLog
from arbora.api.ops import a2a_peers
from arbora.observer import emit as emit_module
from arbora.observer.emit import EventQueue
from tests.a2a.test_peer_registry_served import Clock, _context, _params


@pytest.mark.spec("ARBORA-OPS-R975")
def test_peer_list_and_handoff_event_carry_peer_tenant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = a2a_peers.PeerRegistry(lambda: tmp_path / "a2a_peers.yml", Clock())
    context = _context(registry)

    def call(handler: Any, params: dict[str, Any]) -> Any:
        return asyncio.run(handler(context, params, None))["value"]

    call(a2a_peers.handle_peer_register, _params(name="known", tenant_id="tenant-b"))
    call(a2a_peers.handle_peer_register, _params(name="unknown"))
    listed = {
        p["name"]: p["tenant_id"] for p in call(a2a_peers.handle_peer_list, {})["peers"]
    }
    assert listed == {"known": "tenant-b", "unknown": None}

    queue = EventQueue()
    monkeypatch.setattr(emit_module, "QUEUE", queue)
    item = {
        "work_item_id": "t1",
        "tenant": "tenant-a",
        "metadata": {"a2a_owner_ref": "known", "a2a_peer_tenant": "tenant-b"},
    }
    A2AEventLog._observe_handoff(item, {"state": "completed"}, 3)
    A2AEventLog._observe_handoff(
        {**item, "metadata": {"a2a_owner_ref": "unknown"}}, {"state": "completed"}, 3
    )
    first, second = queue.get_nowait(), queue.get_nowait()
    assert dict(first.attrs) == {
        "peer": "known",
        "direction": "in",
        "peer_tenant": "tenant-b",
    }
    assert "peer_tenant" not in second.attrs  # unknown tenant: no attribute
