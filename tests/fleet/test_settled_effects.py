"""A pack that is not through may make a call stricter, never milder (ARBORA-FLEET-R101.37).

The pass, the merged catalog and the gateway that decides about a call run together here;
only the engine and the server are stand-ins.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from scion_sdk.artifacts import served_pack
from scion_sdk.transports.mcp import McpTransport

from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet import release_proof
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.onboarding import FleetOnboarding
from arbora.fleet.server_registry import install_registry_view
from arbora.fleet.settled_effects import hold_effects, settle_effects
from tests.fleet.external_support import FakeEngine
from tests.fleet.test_connect_contract import ENDPOINT, contract_pack, make_onboarding
from tests.fleet.test_fleet_census_summary import _served
from tests.fleet.test_fleet_import import _Onboarding, _run
from tests.fleet.test_release_proof import ONE, _evidence, _registry, _Session, _view

HINTS = {
    "read": {"readOnlyHint": True, "destructiveHint": False},
    "destructive": {"readOnlyHint": False, "destructiveHint": True},
}


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    install_registry_view(None)
    yield
    install_registry_view(None)


def _pack(**effects: str) -> Any:
    """The engine catalog with the pack of ``one``, whose tools have these effects."""
    tools = tuple(
        SimpleNamespace(
            entry=SimpleNamespace(
                kind="tool",
                entry_revision=1,
                server_name="one",
                upstream_name=name,
                summary=name,
                tool_hints=HINTS[effect],
            ),
            content=SimpleNamespace(body=b'{"input_schema": {"type": "object"}}'),
        )
        for name, effect in effects.items()
    )
    server = SimpleNamespace(
        component=SimpleNamespace(entry_revision=1, server_name="one"),
        registration=object(),
        content=SimpleNamespace(body=b"{}"),
        provides=tools,
    )
    return SimpleNamespace(servers=(server,))


class _Door:
    """Arbora's door to the tools of ``one``, over what the engine holds now."""

    def __init__(self, tmp_path: Any, pack: Any, *, alone: bool = False) -> None:
        self.pack = pack
        #: Whether the server is called as the person who asks.
        self.alone = alone
        #: The server proved its release; the rows of its tools are in the engine.
        self.evidence = _evidence()
        #: What the server listed when arbora last asked it.
        self.listed: list[dict[str, Any]] = []

        async def verified() -> Any:
            return self.pack

        async def live() -> Any:
            info: dict[str, Any] = {
                "tools": self.listed,
                "tool_count": 1,
                "tools_digest": "rows",
            }
            info |= {"error": None, release_proof.EVIDENCE: self.evidence}
            return {"one": info}

        async def sdk() -> Any:
            return ()

        source = CombinedFleetSource(
            verified=verified,
            live=live,
            sdk=sdk,
            on_redeploy=self._ask_again,
            asks_alone=lambda _name: self.alone,
        )
        self._served = _served(tmp_path, source, registered=["one"])
        caller = self._served.caller
        caller.effective_scopes |= {"mcp:delegate"}
        caller.session, caller.direct = object(), True

    def _ask_again(self, _name: str) -> None:
        """Arbora dropped the answer; the next one is new, also with the same tools."""
        self.listed = list(self.listed)
        release_proof.forget_answer("one")

    async def unread(self, tool: str = "wipe") -> bool:
        """Whether a call of this tool is told that the connector is being read."""
        with pytest.raises(OperationRefused) as refused:
            await self.effect(tool)
        return refused.value.details["reason"] == "connector_is_being_read"

    async def effect(self, tool: str = "wipe") -> str:
        """What the gateway decides about a call of this tool."""
        decided = await self._served.gateway.effect(
            None, {"server": "one", "tool": tool}, self._served.caller
        )
        asks = decided.confirm.value != "none"
        assert asks == (decided.effect.value == "destructive")
        return decided.effect.value


class _Pass(_Onboarding):
    """A pass that holds and settles the effects at the steps of the real one."""

    def __init__(self, door: _Door, pack: Any) -> None:
        super().__init__()
        self.door, self.next = door, pack

    async def import_prepared(self, item: Any, *_with: Any) -> None:
        hold_effects(item.name)
        self.door.pack = self.next

    async def finish(self, item: Any) -> None:
        settle_effects(item.name)

    async def once(self, *, refused: bool) -> None:
        self.refused = {"one": "describe"} if refused else {}
        await _run(self, [SimpleNamespace(name="one", url=ONE)])


def _proven(tmp_path: Any) -> ConfiguredView:
    view = _view(tmp_path, one=ONE)
    view.replace(())
    release_proof.keep_proof("one", _evidence())
    return view


@pytest.mark.parametrize(
    ("before", "after"), [("read", "destructive"), ("destructive", "read")]
)
@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_a_changed_effect_counts_milder_only_once_the_pack_is_through(
    tmp_path: Any, before: str, after: str
) -> None:
    _proven(tmp_path)
    door = _Door(tmp_path, _pack(wipe=before))
    first = _Pass(door, door.pack)
    await first.once(refused=False)
    assert await door.effect() == before

    update = _Pass(door, _pack(wipe=after, new="read"))
    await update.once(refused=True)  # the pack is in, its catalog is not
    assert await door.unread()  # until the connector has answered again
    assert await door.effect() == "destructive"
    assert await door.effect("new") == "destructive"  # only the new pack allows it
    await update.once(refused=False)
    assert await door.effect() == after
    assert await door.effect("new") == "read"


@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_a_restart_does_not_loosen_what_waits_for_its_catalog(
    tmp_path: Any,
) -> None:
    engine = FakeEngine()
    registry = _registry(engine, _view(tmp_path, one=ONE))
    registry.load()
    release_proof.keep_proof("one", _evidence())
    door = _Door(tmp_path, _pack(wipe="destructive"))
    await _Pass(door, door.pack).once(refused=False)
    assert await door.effect() == "destructive"
    registry.remember_packs()
    await _Pass(door, _pack(wipe="read")).once(refused=True)
    assert await door.effect() == "destructive"
    registry.remember_packs()

    _registry(engine, _view(tmp_path, one=ONE)).load()  # a restart
    release_proof.keep_proof("one", _evidence())
    again = _Door(tmp_path, door.pack)
    assert await again.effect() == "destructive"
    settle_effects("one")
    assert await again.effect() == "read"


@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_a_pack_without_a_record_asks_until_it_is_through(tmp_path: Any) -> None:
    """The record was not written before the restart, so nobody knows what counted."""
    _proven(tmp_path)
    door = _Door(tmp_path, _pack(look="read"))
    assert await door.effect("look") == "destructive"
    settle_effects("one")
    assert await door.effect("look") == "read"


@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_a_first_pack_keeps_what_the_server_declared(tmp_path: Any) -> None:
    view = _proven(tmp_path)
    view.live_effects["one"] = {"look": "read", "wipe": "destructive"}
    hold_effects("one")
    door = _Door(tmp_path, _pack(look="read", wipe="read", new="read"))
    effects = [await door.effect(tool) for tool in ("look", "wipe", "new")]
    assert effects == ["read", "destructive", "destructive"]


@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_what_a_server_declares_counts_until_the_catalog_has_its_new_pack(
    tmp_path: Any,
) -> None:
    """The proof of a changed release comes before its pack is imported and read."""
    view = _proven(tmp_path)
    door = _Door(tmp_path, _pack(wipe="read"))
    settle_effects("one")
    assert await door.effect() == "read"
    row = {"name": "wipe", "annotations": HINTS["destructive"]}
    changed = json.loads(_evidence("b"))
    door.evidence = json.dumps(changed)
    info = {"tools": [row], release_proof.EVIDENCE: door.evidence}
    release_proof.note_live_effects("one", info)
    release_proof.keep_proof("one", door.evidence)
    assert await door.effect() == "destructive"
    door.pack = _pack(wipe="destructive")
    assert await door.effect() == "destructive"
    settle_effects("one")
    assert await door.effect() == "destructive"
    assert not view.live_effects  # the pack says it itself now


@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_a_connector_that_answers_each_person_asks_until_its_new_pack_is_in(
    tmp_path: Any,
) -> None:
    """Its declaration is kept for nobody, so the older pack alone would say "read"."""
    _proven(tmp_path)
    door = _Door(tmp_path, _pack(wipe="read"), alone=True)
    first = _Pass(door, door.pack)
    await first.once(refused=False)
    assert await door.effect() == "read"

    door.evidence = json.dumps(json.loads(_evidence("b")))
    release_proof.note_live_effects(
        "one", {release_proof.EVIDENCE: door.evidence, release_proof.PER_PERSON: True}
    )
    assert await door.effect() == "destructive"
    release_proof.keep_proof("one", door.evidence)
    assert await door.effect() == "destructive"

    settle_effects("one", _evidence())  # a pass that still brought the old release
    assert await door.effect() == "destructive"
    update = _Pass(door, _pack(wipe="read"))
    await update.once(refused=True)
    assert await door.effect() == "destructive"
    await update.once(refused=False)
    assert await door.effect() == "read"


@pytest.mark.spec("ARBORA-FLEET-R101.31")
@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_another_release_of_the_last_pack_is_judged_again(tmp_path: Any) -> None:
    """Nothing but the release of the pack changes; the part merged before is not kept."""
    _proven(tmp_path)
    door = _Door(tmp_path, _pack(wipe="read"), alone=True)
    settle_effects("one", _evidence())
    assert await door.effect() == "read"
    settle_effects("one", "an older release")
    assert await door.effect() == "destructive"
    settle_effects("one", _evidence())
    assert await door.effect() == "read"


@pytest.mark.spec("ARBORA-FLEET-R101.31")
@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_a_connector_that_begins_to_answer_per_person_is_judged_again(
    tmp_path: Any,
) -> None:
    _proven(tmp_path)
    door = _Door(tmp_path, _pack(wipe="read"))
    settle_effects("one", "an older release")
    # The present release says of itself that the tool only reads.
    said = {"tools": [{"name": "wipe", "annotations": HINTS["read"]}]}
    release_proof.note_live_effects("one", said | {release_proof.EVIDENCE: _evidence()})
    assert await door.effect() == "read"
    door.alone = True
    assert await door.effect() == "destructive"


@pytest.mark.spec("ARBORA-FLEET-R101.41")
async def test_an_older_answer_of_the_server_makes_its_pack_no_milder(
    tmp_path: Any,
) -> None:
    _proven(tmp_path)
    settle_effects("one")
    door = _Door(tmp_path, _pack(wipe="destructive"))
    door.listed = [{"name": "wipe", "annotations": HINTS["read"]}]
    assert await door.effect() == "destructive"


@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_the_onboarding_holds_the_effects_until_the_catalog_is_stored(
    tmp_path, monkeypatch
) -> None:
    """The real pass, not the double above, holds and settles at the right steps."""
    view = _view(tmp_path, crm=ENDPOINT.url)
    view.replace(())
    view.pack_effects = {"crm": {"wipe": "destructive"}}
    view.settled = {"crm"}
    held_at: dict[str, Any] = {}
    onboarding, _ = make_onboarding([contract_pack()] * 2, monkeypatch)
    step = onboarding._import_pack

    async def import_pack(*args: Any) -> None:
        held_at["import"] = dict(view.held_effects)
        await step(*args)

    async def refuse(group: Any) -> dict[str, Exception]:
        held_at["catalog"] = dict(view.held_effects)
        return {"crm": ValueError("refused")}

    monkeypatch.setattr(onboarding, "_import_pack", import_pack)
    with monkeypatch.context() as refused:
        refused.setattr(onboarding, "describe", refuse)
        with pytest.raises(ValueError, match="refused"):
            await onboarding.onboard(ENDPOINT, auth=None)
    present = {"crm": {"wipe": "destructive"}}
    assert held_at == {"import": present, "catalog": present}
    assert "crm" not in view.settled and view.held_effects == present
    await onboarding.onboard(ENDPOINT, auth=None)
    assert "crm" in view.settled and not view.held_effects


@pytest.mark.spec("ARBORA-FLEET-R101.37")
async def test_the_pack_of_a_release_that_came_after_the_proof_waits(
    tmp_path, monkeypatch
) -> None:
    """The connector is replaced between its proof and the capture of its pack."""
    _view(tmp_path, crm=ENDPOINT.url).replace(())
    served = [_evidence()]
    named = dataclasses.replace(ENDPOINT, private_hosts=("crm",))

    async def admitted(_self: Any, endpoint: Any, *, auth: Any) -> dict[str, Any]:
        release_proof.keep_proof(endpoint.name, served[0])
        proven = {"state": "recorded", "verified": True}
        served[:] = served[1:] or served
        return proven

    @asynccontextmanager
    async def session(*_: Any) -> Any:
        yield _Session(served[0])

    async def pack(*_: Any, **__: Any) -> Any:
        return contract_pack()

    monkeypatch.setattr(FleetOnboarding, "_admit_release", admitted)
    monkeypatch.setattr(McpTransport, "session", session)
    monkeypatch.setattr(served_pack, "build_served_pack", pack)
    doubles, _ = make_onboarding([], monkeypatch)
    onboarding = dataclasses.replace(doubles, capture=None)

    served.append(_evidence("b"))
    assert await onboarding.prepare(named, auth=None) is None
    note = onboarding.surfaces["crm"]
    assert note["onboarding_state"] == "release_unproven"
    assert note["release"] == {
        "state": "unproven",
        "code": "RELEASE_CHANGED",
        "verified": False,
    }
    # The status names the same: the proof of the release before does not stay.
    assert release_proof.proven_evidence("crm") == ""
    assert release_proof.release_proofs()["crm"]["state"] != "proven"
    # The next pass proves the release that is served by then, and reads its pack.
    item = await onboarding.prepare(named, auth=None)
    assert item is not None and item.evidence == _evidence("b")


@pytest.mark.spec("ARBORA-FLEET-R041.17.9")
async def test_a_pack_keeps_the_release_that_it_was_captured_with(
    tmp_path, monkeypatch
) -> None:
    """Another release is proven between the capture and the import (R101.37)."""
    _view(tmp_path, crm=ENDPOINT.url).replace(())
    release_proof.keep_proof("crm", _evidence())
    onboarding, imports = make_onboarding([contract_pack()], monkeypatch)

    async def proven_meanwhile(*_: Any) -> tuple[Any, ...]:
        release_proof.keep_proof("crm", _evidence("b"))
        return ()

    monkeypatch.setattr(onboarding, "_admit_definitions", proven_meanwhile)
    item = await onboarding.prepare(ENDPOINT, auth=None)
    assert item.evidence == _evidence()
    failed = await onboarding.import_group([item])
    assert failed["crm"].code == "CONNECTOR_CHANGED" and not imports


@pytest.mark.spec("ARBORA-FLEET-R041.17.9")
@pytest.mark.parametrize("change", ["address", "removed", "proof"])
async def test_a_connector_that_changed_since_it_was_read_is_not_imported(
    change: str, tmp_path, monkeypatch
) -> None:
    view = _view(tmp_path, crm=ENDPOINT.url)
    view.replace(())
    onboarding, imports = make_onboarding([contract_pack()], monkeypatch)
    item = await onboarding.prepare(ENDPOINT, auth=None)
    if change == "proof":
        release_proof.keep_proof("crm", _evidence())
    else:
        _view(tmp_path, crm="http://other/mcp") if change == "address" else _view(
            tmp_path, one=ONE
        )
    failed = await onboarding.import_group([item])
    assert failed["crm"].code == "CONNECTOR_CHANGED" and not imports
