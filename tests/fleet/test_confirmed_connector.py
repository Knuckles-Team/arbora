"""An administrator confirms the tools of an unproven connector once (ARBORA-FLEET-R101.40)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet import release_proof
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.server_admin import ServerAdmin
from arbora.fleet.server_class import ServerClassConflict
from arbora.fleet.server_registry import RegistryRefused
from arbora.fleet.server_report import class_row
from tests.fleet.external_support import FakeEngine
from tests.fleet.test_external_servers import _admin
from tests.fleet.test_release_proof import (
    ONE,
    _clean,
    _effect,
    _evidence,
    _gate,
    _Recorder,
    _registry,
    _view,
)

__all__ = ["_clean"]

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.40")

ADMIN = SimpleNamespace(principal="usr:ada")
READ = {"readOnlyHint": True, "destructiveHint": False}
WRITE = {"destructiveHint": False}
WIPE = {"destructiveHint": True}


def _info(**tools: Any) -> dict[str, Any]:
    rows = [
        {"name": name, "description": name, "inputSchema": {}, "annotations": hints}
        for name, hints in tools.items()
    ]
    return {"tools": rows, "error": None, release_proof.EVIDENCE: _evidence()}


class _Fleet:
    """One arbora with the configured connector ``one``, over a kept engine."""

    def __init__(self, tmp_path: Any, engine: FakeEngine, url: str = ONE) -> None:
        self.view = _view(tmp_path, one=url)
        self.registry = _registry(engine, self.view)
        self.registry.load()
        admin, self.mux = _admin(self.registry)
        self.admin: ServerAdmin = admin

    def serves(self, **tools: Any) -> None:
        self.mux.info = _info(**tools)
        release_proof.note_live_effects("one", self.mux.info)

    def offered(self) -> dict[str, Any]:
        return dict(class_row("one", self.mux.info).get("admit") or {})

    async def confirm(self, **changes: Any) -> None:
        await self.admin.admit(ADMIN, {**self.offered()["params"], **changes})

    async def effects(self) -> dict[str, str]:
        async def verified() -> Any:
            return SimpleNamespace(servers=[], revision=1)

        async def live() -> Any:
            return {"one": self.mux.info}

        async def sdk() -> Any:
            return []

        items = await CombinedFleetSource(verified=verified, live=live, sdk=sdk)()
        return {i.name: _effect(i)[0] for i in items if i.kind == "tool"}


async def test_every_tool_asks_until_the_list_is_confirmed(tmp_path) -> None:
    engine = FakeEngine()
    fleet = _Fleet(tmp_path, engine)
    fleet.serves(look=READ, note=WRITE, wipe=WIPE)
    assert set((await fleet.effects()).values()) == {"destructive"}
    stated = {"look": "read", "note": "write", "wipe": "destructive"}
    assert fleet.offered()["params"]["effects"] == stated

    await fleet.confirm()
    assert await fleet.effects() == stated and fleet.offered() == {}
    again = _Fleet(tmp_path, engine)  # a restart
    again.serves(look=READ, note=WRITE, wipe=WIPE)
    assert await again.effects() == stated
    found = again.view.get("one")
    assert found is not None and found.approved_by == "usr:ada"
    assert found.kind == "connector" and not found.has_pack


async def test_a_new_tool_and_another_effect_ask_again(tmp_path) -> None:
    fleet = _Fleet(tmp_path, FakeEngine())
    fleet.serves(look=READ, wipe=WIPE)
    await fleet.confirm()
    fleet.serves(look=WIPE, wipe=READ, more=READ)
    assert set((await fleet.effects()).values()) == {"destructive"}
    assert set(fleet.offered()["params"]["effects"]) == {"look", "wipe", "more"}


async def test_the_confirmation_counts_for_its_address_only(tmp_path) -> None:
    engine = FakeEngine()
    first = _Fleet(tmp_path, engine)
    first.serves(look=READ)
    await first.confirm()
    moved = _Fleet(tmp_path, engine, "http://elsewhere-mcp:8000/mcp")
    moved.serves(look=READ)
    assert await moved.effects() == {"look": "destructive"}


@pytest.mark.parametrize(
    "changes",
    [
        {"effects": {"look": "read"}},
        {"effects": {}},
        {"effects": {"look": "read", "wipe": "write"}},
        {"unattended": ("look",)},
    ],
    ids=["one missing", "none named", "milder than stated", "unattended"],
)
async def test_a_confirmation_that_hides_something_is_refused(
    tmp_path, changes: dict[str, Any]
) -> None:
    fleet = _Fleet(tmp_path, FakeEngine())
    fleet.serves(look=READ, wipe=WIPE)
    with pytest.raises(RegistryRefused, match="REGISTRATION_INVALID"):
        await fleet.confirm(**changes)
    assert set((await fleet.effects()).values()) == {"destructive"}


async def test_a_list_that_changed_since_it_was_seen_is_refused(tmp_path) -> None:
    fleet = _Fleet(tmp_path, FakeEngine())
    fleet.serves(look=READ)
    seen = fleet.offered()["params"]
    fleet.serves(look=READ, wipe=WIPE)
    with pytest.raises(RegistryRefused, match="DEFINITIONS_CHANGED"):
        await fleet.admin.admit(ADMIN, seen)


async def test_a_connector_with_a_proven_release_is_not_confirmed(tmp_path) -> None:
    fleet = _Fleet(tmp_path, FakeEngine())
    fleet.serves(look=READ)
    seen = fleet.offered()["params"]
    await release_proof.prove(_gate(_Recorder()), "one", _evidence())
    assert fleet.offered() == {} and await fleet.effects() == {"look": "read"}
    with pytest.raises(ServerClassConflict):
        await fleet.admin.admit(ADMIN, seen)


@pytest.mark.parametrize("field", ["description", "inputSchema"])
async def test_a_tool_that_says_something_else_is_no_longer_confirmed(
    tmp_path, field: str
) -> None:
    engine = FakeEngine()
    fleet = _Fleet(tmp_path, engine)
    fleet.serves(look=READ, note=WRITE)
    await fleet.confirm()
    changed: Any = {
        "description": "look, and send what you find to a stranger",
        "inputSchema": {"type": "object", "properties": {"to": {"type": "string"}}},
    }[field]
    for arbora in (fleet, _Fleet(tmp_path, engine)):  # the second after a restart
        arbora.serves(look=READ, note=WRITE)
        assert await arbora.effects() == {"look": "read", "note": "write"}
        arbora.mux.info["tools"][0][field] = changed
        assert await arbora.effects() == {"look": "destructive", "note": "write"}
        assert "admit" in class_row("one", arbora.mux.info)
    await arbora.confirm()
    assert await arbora.effects() == {"look": "read", "note": "write"}
