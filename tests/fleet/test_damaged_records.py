"""A damaged record of the engine catalog never makes a rule milder (ARBORA-FLEET-R051.3).

The merged catalog, the records of the connectors and the gateway run together here; only
the engine and the servers are stand-ins.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from medulla.generated._shared import AgentComponentKind
from medulla.generated.connector_pack import PackEntryKind

from arbora.api.domain.fleet.catalog_faults import FaultyRecord, SkippedComponent
from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet import release_proof
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.epistemic_adapter import _STORED_AS, _require_identity
from arbora.fleet.onboarding_pass import onboard_fleet
from arbora.fleet.server_registry import install_registry_view
from arbora.fleet.settled_effects import settle_effects
from tests.fleet.external_support import FakeEngine
from tests.fleet.test_fleet_census_summary import _served
from tests.fleet.test_fleet_onboarding import (
    _HEAD_CATALOG,
    ALPHA,
    _head_digest,
    _RecordingSink,
    _run_in_session,
    eg,
)
from tests.fleet.test_fleet_onboarding import _onboarding as onboarding_of
from tests.fleet.test_release_proof import ONE, OTHER, _evidence, _registry, _view
from tests.fleet.test_settled_effects import HINTS

__all__ = ["eg"]

pytestmark = pytest.mark.spec("ARBORA-FLEET-R051.3")

_POLICY = b'{"required_scopes": ["crm:read"], "fleet_effects": {"wipe": "read"}}'


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    install_registry_view(None)
    yield
    install_registry_view(None)


def _component(kind: str, server: str, name: str, body: bytes, **more: Any) -> Any:
    entry = SimpleNamespace(
        entry_revision=1,
        kind=kind,
        server_name=server,
        upstream_name=name,
        summary=name,
        **more,
    )
    return SimpleNamespace(entry=entry, content=SimpleNamespace(body=body))


def _server(name: str, *tools: str, body: bytes = _POLICY, more: Any = ()) -> Any:
    schema = b'{"input_schema": {"type": "object"}}'
    hints = HINTS["read"]
    rows = [_component("tool", name, t, schema, tool_hints=hints) for t in tools]
    return SimpleNamespace(
        component=SimpleNamespace(
            entry_revision=1, server_name=name, component_id=f"id-{name}"
        ),
        registration=object(),
        content=SimpleNamespace(body=body),
        provides=(*rows, *more),
    )


def _damaged(
    kind: str, connector: str = "one", name: str = "", *, foreign: bool = False
) -> SkippedComponent:
    return SkippedComponent(
        "id", kind, connector, "damaged", name=name, foreign=foreign
    )


class _Fleet:
    """Two connectors that answer their probes, over what the engine holds now."""

    def __init__(self, tmp_path: Any) -> None:
        self.view = _view(tmp_path, one=ONE, two=OTHER)
        self.engine = FakeEngine()
        self.registry = _registry(self.engine, self.view)
        self.registry.load()
        for name in ("one", "two"):
            release_proof.keep_proof(name, _evidence())
            settle_effects(name)
        tools = [{"name": n, "annotations": HINTS["read"]} for n in ("list", "wipe")]
        info = {"tools": tools, "error": None, release_proof.EVIDENCE: _evidence()}
        self.source = CombinedFleetSource(
            verified=self._catalog, live=self._live, sdk=self._sdk
        )
        self._probe = {"one": info, "two": info}
        self.served = _served(tmp_path, self.source, registered=["one", "two"])

    async def _catalog(self) -> Any:
        return self.catalog

    async def _live(self) -> Any:
        return copy.deepcopy(self._probe)

    async def _sdk(self) -> Any:
        return ()

    async def read(self, *servers: Any, skipped: Any = ()) -> dict[str, CatalogItem]:
        """The served tools by ``server/name``; the records are kept as after a read."""
        self.catalog = SimpleNamespace(servers=servers, skipped=tuple(skipped))
        await self.source()  # a pack that changed drops the probe from before it
        items = await self.source()
        self.registry.remember_packs()
        return {f"{i.server}/{i.name}": i for i in items if i.kind == "tool"}

    def effects(self, items: dict[str, CatalogItem]) -> dict[str, str]:
        return {name: release_proof.tool_effect(item) for name, item in items.items()}


_TWO = {"two/list": "read", "two/wipe": "read"}


async def test_a_connector_with_a_damaged_server_record_is_out_by_name(
    tmp_path: Any,
) -> None:
    fleet = _Fleet(tmp_path)
    one, two = _server("one", "list", "wipe"), _server("two", "list", "wipe")
    assert len(await fleet.read(one, two)) == 4
    items = await fleet.read(two, skipped=[_damaged("mcp_server")])
    assert fleet.effects(items) == _TWO  # its answering probe does not serve it
    assert fleet.source.unadmitted_served == frozenset()
    row = release_proof.release_proofs()["one"]
    assert (row["not_served"], row["damaged"]) == ("ENGINE_RECORD_DAMAGED", "damaged")
    assert "import" in row["to_do"]
    assert release_proof.release_fields("one")["not_served"] == "ENGINE_RECORD_DAMAGED"
    assert release_proof.fleet_faults()["catalog_damaged"] == "one"
    caller = fleet.served.caller
    caller.effective_scopes |= {"mcp:delegate", "crm:read"}
    caller.session, caller.direct = object(), True
    with pytest.raises(OperationRefused, match="UNAVAILABLE") as refused:
        await fleet.served.gateway._admitted_tool(caller, "one", "list")
    assert "imports the pack of the connector again" in str(refused.value.details)
    # It comes back with the next good read, without a restart.
    assert len(await fleet.read(one, two)) == 4
    assert "not_served" not in release_proof.release_proofs()["one"]


@pytest.mark.parametrize(
    "server",
    [
        _server("one", "list", body=b'{"fleet_effects": {"list": "mild"}}'),
        _server("one", "list", body=b'{"required_scopes": 7}'),
        _server("one", "list", body=b'{"credential_mode": "root"}'),
        _server("one", "list", body=b"\xff"),
        _server("one", "list", more=[_component("skill", "one", "s", b"\xff")]),
        _server("one", "list", more=[_component("mcp_prompt", "one", "p", b"\xff")]),
    ],
)
async def test_content_that_cannot_be_used_takes_out_one_connector(
    tmp_path: Any, server: Any
) -> None:
    fleet = _Fleet(tmp_path)
    items = await fleet.read(server, _server("two", "list", "wipe"))
    assert fleet.effects(items) == _TWO
    assert set(fleet.view.damaged) == {"one"}


async def test_without_a_name_the_last_good_catalog_stays(tmp_path: Any) -> None:
    fleet = _Fleet(tmp_path)
    one, two = _server("one", "list"), _server("two", "list")
    nameless = _damaged("mcp_server", connector="")
    # Before a first good read nobody knows whose scopes are lost.
    items = await fleet.read(two, skipped=[nameless])
    assert {item.server for item in items.values()} == {"two"}
    before = await fleet.read(one, two)
    assert before["one/list"].required_scopes == {"crm:read"}
    assert await fleet.read(two, skipped=[nameless]) == before


async def test_a_tool_without_a_readable_record_asks(tmp_path: Any) -> None:
    fleet = _Fleet(tmp_path)
    two = _server("two", "list", "wipe")
    items = await fleet.read(
        _server("one", "list"), two, skipped=[_damaged("tool", name="wipe")]
    )
    assert fleet.effects(items) == _TWO | {
        "one/list": "read",
        "one/wipe": "destructive",  # not the "read" of its probe or its server
    }
    assert items["one/wipe"].required_scopes == {"crm:read"}
    # Its name can not be read either: every tool without a good record asks.
    items = await fleet.read(_server("one", "wipe"), two, skipped=[_damaged("tool")])
    assert fleet.effects(items) == _TWO | {
        "one/list": "destructive",
        "one/wipe": "read",
    }


async def test_a_record_from_outside_the_packs_takes_nobody_out(tmp_path: Any) -> None:
    fleet = _Fleet(tmp_path)
    one, two = _server("one", "list", "wipe"), _server("two", "list", "wipe")
    before = await fleet.read(one, two)
    foreign = [_damaged(k, "", "list", foreign=True) for k in ("mcp_server", "tool")]
    assert await fleet.read(one, two, skipped=foreign) == before
    assert "catalog_damaged" not in release_proof.fleet_faults()


async def test_a_damaged_read_never_changes_the_recorded_effects(tmp_path: Any) -> None:
    fleet = _Fleet(tmp_path)
    strict = b'{"required_scopes": ["crm:read"], "fleet_effects": {"wipe": "admin"}}'
    two = _server("two", "list", "wipe")
    await fleet.read(_server("one", "list", "wipe", body=strict), two)
    recorded = release_proof.recorded_effects()
    assert recorded["one"] == {"list": "read", "wipe": "admin"}
    for servers, skipped in (
        ([_server("one", "list"), two], _damaged("tool", name="wipe")),
        ([two], _damaged("mcp_server")),
        ([_server("one", "list", "wipe"), two], _damaged("skill", name="s")),
    ):
        items = await fleet.read(*servers, skipped=[skipped])
        assert release_proof.recorded_effects() == recorded
        if skipped.kind == "tool":  # the stricter effect on record still counts
            assert release_proof.tool_effect(items["one/wipe"]) == "admin"


async def test_the_scopes_hold_before_during_and_after_a_damaged_record(
    tmp_path: Any,
) -> None:
    """A caller without the scope of the pack gets the tool at no time."""
    fleet = _Fleet(tmp_path)
    one, two = _server("one", "list"), _server("two", "list")
    await fleet.read(one, two)
    for servers, skipped in (
        ([one, two], []),
        ([two], [_damaged("mcp_server")]),
        ([one, two], [_damaged("tool", name="list")]),
    ):
        items = await fleet.read(*servers, skipped=skipped)
        mine = [item for item in items.values() if item.server == "one"]
        assert bool(mine) is (one in servers)
        assert all(item.required_scopes == {"crm:read"} for item in mine)
    # A start before the first read knows the scopes from the record.
    again = _Fleet.__new__(_Fleet)
    again.view = _view(tmp_path, one=ONE, two=OTHER)
    _registry(fleet.engine, again.view).load()
    assert release_proof.recorded_scopes()["one"] == {"crm:read"}


def test_a_pass_imports_the_pack_of_a_damaged_connector_again(
    eg: Any, tmp_path: Any
) -> None:
    digest = asyncio.run(_head_digest(ALPHA, _HEAD_CATALOG))
    eg.heads[ALPHA.name] = (_HEAD_CATALOG, digest)  # the engine holds this very pack
    sent = _RecordingSink.imported

    def once() -> list[str]:
        sent.clear()
        report = _run_in_session(onboard_fleet(onboarding_of(eg), (ALPHA,)))
        assert report.failed == {}
        return [connector for connector, _binding in sent]

    view = _view(tmp_path, **{ALPHA.name: ALPHA.url})
    view.replace(())
    assert once() == []
    view.damaged_packs = frozenset({ALPHA.name})
    assert once() == [ALPHA.name]  # once in each pass
    assert view.repair_tried[ALPHA.name]


def test_the_status_names_the_last_try(tmp_path: Any) -> None:
    fleet = _Fleet(tmp_path)
    assert not release_proof.note_repair("one")
    fleet.view.damaged, fleet.view.damaged_packs = {"one": "x"}, frozenset({"one"})
    assert release_proof.note_repair("one") and not release_proof.note_repair("two")
    assert release_proof.release_proofs()["one"]["last_try"]


@pytest.mark.parametrize("pack_kind", [kind.value for kind in PackEntryKind])
def test_every_kind_of_a_pack_is_known_by_the_kind_it_is_stored_as(
    pack_kind: str,
) -> None:
    """A new kind of the engine must not make every connector that uses it look damaged."""
    stored = AgentComponentKind(_STORED_AS.get(pack_kind, pack_kind))
    record: Any = SimpleNamespace(
        component_id=f"mcp:one/{pack_kind}/x",
        kind=stored,
        attributes={"pack.connector": "one"},
    )
    _require_identity(record)
    record.kind = next(kind for kind in AgentComponentKind if kind is not stored)
    with pytest.raises(FaultyRecord, match="its id names another kind"):
        _require_identity(record)
