"""The merge of each server by itself gives what one merge of all gives (R101.31)."""

from __future__ import annotations

import asyncio
import copy
import json
import random
import threading
from collections.abc import Iterator
from dataclasses import fields
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.catalog_faults import SkippedComponent
from arbora.fleet import release_proof
from arbora.fleet.catalog_items import PACK_ANNOTATION_FIELDS, CatalogItem
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.server_class import INSTRUCTIONS_KEY
from arbora.fleet.server_registry import (
    ServerRegistration,
    install_registry_view,
    registry_view,
)
from arbora.fleet.settled_effects import hold_effects, settle_effects
from tests.fleet.test_release_proof import _evidence, _view

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.31")

#: ``a/b`` can make the ids of ``a``; ``late`` is in no fleet file.
NAMES = ("a", "b", "c", "d", "out", "late", "a/b")
INSIDE = {name: f"http://{name}.svc:8000/mcp" for name in ("a", "b", "c", "d")}
OUTSIDE = "https://out.example.com/mcp"
WORDS = ("list", "wipe", "b/x", "x")
HINTS: tuple[dict[str, bool] | None, ...] = (
    None,
    {},
    {"readOnlyHint": True, "destructiveHint": False},
    {"readOnlyHint": False, "destructiveHint": True},
    {"readOnlyHint": False, "destructiveHint": False},
)
BODIES = (
    b"{}",
    b'{"required_scopes": ["crm:read"], "fleet_effects": {"wipe": "read"}}',
)
BROKEN = (b"no json", b'{"credential_mode": "service"}')
#: What a merge writes into the view for the paths without a catalog.
NOTED = (
    "live_effects",
    "pack_effects",
    "pack_scopes",
    "unasked",
    "damaged",
    "damaged_packs",
)


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    install_registry_view(None)
    yield
    install_registry_view(None)


class _OneMerge(CombinedFleetSource):
    """The reference: it always merges all servers in one go."""

    def _server_by_server(self, *_given: Any) -> None:
        return None


class _World:
    """What the engine holds, what the servers answer and what the registry knows."""

    def __init__(self, seed: int, *, view: Any, sound: bool = True) -> None:
        self.chance = random.Random(seed)
        #: Whether each record can be used and no id can belong to two servers.
        self.sound = sound
        self.view = view
        self.stored: dict[str, Any] = {}
        self.probes: dict[str, dict[str, Any]] = {}
        self.more: dict[str, Any] = {"unread": True}
        self.sdk: list[dict[str, Any]] = []
        self.snapshot = self._snapshot()

    def _snapshot(self) -> Any:
        """A new read of the engine: every record is a new object."""
        servers = tuple(map(copy.deepcopy, self.stored.values()))
        return SimpleNamespace(**{"servers": servers} | self.more)

    def _some(self) -> list[str]:
        return [word for word in WORDS if self.chance.random() < 0.6]

    def _row(self, name: str) -> dict[str, Any]:
        row = {"name": name, "description": self.chance.choice(("one", "two"))}
        hints = self.chance.choice(HINTS)
        schema = self.chance.choice(({}, {"type": "object"}))
        return row | {"inputSchema": schema} | ({"annotations": hints} if hints else {})

    def _tool(self, server: str, name: str) -> Any:
        entry = SimpleNamespace(
            kind=self.chance.choice(("tool", "tool", "skill", "mcp_prompt")),
            entry_revision=self.chance.randrange(3),
            server_name=server,
            upstream_name=name,
            summary=self.chance.choice(("one", "two")),
            tool_hints=self.chance.choice(HINTS),
        )
        body = self.chance.choice((b'{"input_schema": {"type": "object"}}', b"{}"))
        return SimpleNamespace(entry=entry, content=SimpleNamespace(body=body))

    # -- what can happen ------------------------------------------------------------

    def answers(self, name: str) -> None:
        proven = self.view.proven_evidence(name) if self.view else ""
        info: dict[str, Any] = {
            "tools": [self._row(word) for word in self._some()],
            "native_prompts": [{"name": word} for word in self._some()],
            "resources": [{"uri": f"docs://{word}"} for word in self._some()],
            "skills": [{"name": word} for word in self._some()],
            "error": self.chance.choice((None, None, None, "down")),
            "instructions": self.chance.choice(("", "Be kind.")),
            release_proof.EVIDENCE: self.chance.choice(("", _evidence(), proven)),
        }
        if self.chance.random() < 0.2:
            info["catalog_family_errors"] = {"prompts": "no"}
        if self.chance.random() < 0.2:
            info |= {"tools": [], "tool_count": 3}
        self.probes[name] = info
        release_proof.note_live_effects(name, info)
        if self.view:
            self.view.note_first_sight(name, info)

    def is_gone(self, name: str) -> None:
        self.probes.pop(name, None)

    def is_stored(self, name: str) -> None:
        damaged = not self.sound and self.chance.random() < 0.1
        server = "b" if damaged and self.chance.random() < 0.5 else name
        body = self.chance.choice(BROKEN if damaged else BODIES)
        self.stored[name] = SimpleNamespace(
            component=SimpleNamespace(
                entry_revision=self.chance.randrange(3),
                server_name=name,
                component_id=f"id-{name}",
            ),
            registration=self.chance.choice((object(), object(), object(), None)),
            content=SimpleNamespace(body=body),
            provides=tuple(self._tool(server, word) for word in self._some()),
        )

    def leaves_the_engine(self, name: str) -> None:
        self.stored.pop(name, None)

    def is_read(self, name: str) -> None:
        self.more = {}
        if not self.sound and self.chance.random() < 0.2:
            kind = self.chance.choice(("mcp_server", "tool"))
            named = self.chance.choice((name, ""))
            fault = SkippedComponent("id", kind, named, "damaged", name="wipe")
            self.more = {"skipped": (fault,)}

    def is_registered(self, name: str) -> None:
        if self.view is None or "/" in name:
            return
        found, digests = self.view.get(name), {INSTRUCTIONS_KEY: "0" * 64}
        url = found.url if found else "http://late.svc:8000/mcp"
        self.view.put(
            ServerRegistration(
                name=name,
                url=url,
                kind="external" if name == "out" else "connector",
                desired=self.chance.choice(("enabled", "enabled", "disabled")),
                effects={"list": "read", "wipe": "destructive"},
                approved=self.chance.choice(({}, digests)),
                approved_by=self.chance.choice(("", "somebody")),
                has_pack=self.chance.random() < 0.5,
                pack_scopes=self.chance.choice((None, (), ("crm:read",))),
            )
        )

    def is_proven(self, name: str) -> None:
        if self.view and self.view.get(name):
            release_proof.keep_proof(name, _evidence())

    def loses_its_proof(self, name: str) -> None:
        if self.view:
            self.view.drop_proof(name)

    def gets_a_pack(self, name: str) -> None:
        self.chance.choice((hold_effects, settle_effects))(name)

    def has_an_sdk_entry(self, name: str) -> None:
        entry = {"pack": name, "name": "one", "op": "x"}
        entry |= dict.fromkeys(PACK_ANNOTATION_FIELDS, "said")
        self.sdk = [entry] * self.chance.choice((0, 0, 1, 1, 1, 2))

    def moves(self) -> None:
        """Between one and four things happen before somebody reads."""
        happens = (
            *(self.answers, self.answers, self.is_stored, self.is_stored),
            *(self.is_gone, self.leaves_the_engine, self.is_read, self.is_registered),
            *(self.is_proven, self.loses_its_proof, self.gets_a_pack),
            self.has_an_sdk_entry,
        )
        names = NAMES[: 6 if self.sound else 7]
        for _ in range(self.chance.randrange(1, 5)):
            self.chance.choice(happens)(self.chance.choice(names))
        self.snapshot = self._snapshot()

    # -- what a source reads ---------------------------------------------------------

    def source(self, made: type[CombinedFleetSource], told: list[str]) -> Any:
        async def verified() -> Any:
            return self.snapshot

        async def live() -> Any:
            return dict(self.probes)

        async def sdk() -> Any:
            return self.sdk

        return made(verified=verified, live=live, sdk=sdk, on_redeploy=told.append)


def _noted(view: Any) -> dict[str, Any]:
    return {name: copy.copy(getattr(view, name)) for name in NOTED} if view else {}


def _every_field(items: tuple[CatalogItem, ...]) -> str:
    """The items with the fields that neither the text nor the comparison shows."""
    return repr([[(f.name, getattr(i, f.name)) for f in fields(i)] for i in items])


async def _outcome(source: Any, view: Any, before: dict[str, Any]) -> Any:
    """What one read gives and leaves behind, from the state ``before``."""
    for name, value in before.items():
        setattr(view, name, copy.copy(value))
    try:
        items = _every_field(await source())
    except (KeyError, ValueError) as fault:
        items = repr(fault)
    return items, _noted(view), source.unadmitted_served, source.held


@pytest.mark.parametrize("registry", [True, False], ids=["registry", "no-registry"])
@pytest.mark.parametrize("sound", [True, False], ids=["sound", "damaged"])
@pytest.mark.parametrize("seed", range(6))
async def test_random_changes_give_what_one_merge_of_all_gives(
    tmp_path: Any, seed: int, sound: bool, registry: bool
) -> None:
    view = _view(tmp_path, **INSIDE, out=OUTSIDE) if registry else None
    if view:
        view.replace(())
    world = _World(seed, view=view, sound=sound)
    told: list[Any] = []
    expected_told: list[Any] = []
    source = world.source(CombinedFleetSource, told)
    reference = world.source(_OneMerge, expected_told)
    for _ in range(120):
        world.moves()
        before = _noted(view)
        expected = await _outcome(reference, view, before)
        assert await _outcome(source, view, before) == expected
        assert told == expected_told


def _pack(name: str) -> Any:
    entry = SimpleNamespace(
        kind="tool", entry_revision=1, server_name=name, upstream_name="list"
    )
    entry.summary, entry.tool_hints = "", None
    return SimpleNamespace(
        component=SimpleNamespace(entry_revision=1, server_name=name, component_id=""),
        registration=object(),
        content=SimpleNamespace(body=json.dumps({"config": {}}).encode()),
        provides=(SimpleNamespace(entry=entry, content=SimpleNamespace(body=b"{}")),),
    )


def _counted(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """The servers of each merge that is made from now on."""
    merged, real = [], CombinedFleetSource._merge_all

    def counting(self: Any, read: Any, probe: Any, *given: Any, **more: Any) -> Any:
        names = {s.component.server_name for s in read.servers} | set(probe)
        merged.append(tuple(sorted(names)))
        return real(self, read, probe, *given, **more)

    monkeypatch.setattr(CombinedFleetSource, "_merge_all", counting)
    return merged


async def test_only_the_servers_that_changed_are_merged_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(1, view=None)
    world.stored, world.more = {name: _pack(name) for name in "abcd"}, {}
    world.probes = {name: {"tools": [{"name": "list"}]} for name in "abcd"}
    world.snapshot = world._snapshot()
    source, merged = world.source(CombinedFleetSource, []), _counted(monkeypatch)
    first = await source()
    assert merged == [("a",), ("b",), ("c",), ("d",)]
    world.probes["b"] = {"tools": [{"name": "list"}, {"name": "wipe"}]}
    world.probes["d"] = {"tools": []}
    second = await source()
    assert merged[4:] == [("b",), ("d",)]  # two changes at once are one merge
    names = [f"{item.server}/{item.name}" for item in second]
    assert names == ["a/list", "b/list", "b/wipe", "c/list"]
    assert second[0] is first[0]
    del world.stored["a"], world.probes["a"]
    world.snapshot = world._snapshot()
    assert [item.server for item in await source()] == ["b", "b", "c"]
    assert len(merged) == 6
    assert registry_view() is None


async def test_servers_that_arrive_one_by_one_are_each_merged_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The engine is read again after each arrival, so all records are new objects."""
    world, names = _World(1, view=None), [f"s{number:02}" for number in range(30)]
    world.more = {}
    world.probes = {name: {"tools": [{"name": "list"}]} for name in names}
    world.snapshot = world._snapshot()
    source, reference = (world.source(m, []) for m in (CombinedFleetSource, _OneMerge))
    await source()  # every server answered, and the engine holds no pack yet
    merged = _counted(monkeypatch)
    for name in names:
        world.stored[name] = _pack(name)
        world.snapshot = world._snapshot()
        found, before = await source(), len(merged)
        assert _every_field(found) == _every_field(await reference())
        del merged[before:]
    assert merged == [(name,) for name in names]


@pytest.mark.parametrize("fault", ["another-name", "twice"])
async def test_records_that_claim_the_same_id_are_judged_together(fault: str) -> None:
    world = _World(1, view=None)
    world.stored, world.more = {name: _pack(name) for name in "ab"}, {}
    if fault == "twice":
        world.stored["again"] = _pack("a")
        world.stored["again"].provides[0].entry.upstream_name = "wipe"
    else:
        world.stored["a"].provides += _pack("b").provides
    world.snapshot = world._snapshot()
    items = await world.source(CombinedFleetSource, [])()
    names = ["a/list", "a/wipe", "b/list"] if fault == "twice" else ["a/list", "b/list"]
    assert [f"{item.server}/{item.name}" for item in items] == names
    reference = await world.source(_OneMerge, [])()
    assert _every_field(items) == _every_field(reference)


async def test_two_threads_that_read_at_once_share_one_merge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(1, view=None)
    world.probes = {name: {"tools": [{"name": "list"}]} for name in "abcd"}
    source, merged = world.source(CombinedFleetSource, []), _counted(monkeypatch)
    together, found = threading.Barrier(4), []

    def read() -> None:
        together.wait()
        found.append(asyncio.run(source()))

    threads = [threading.Thread(target=read) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        await asyncio.to_thread(thread.join)
    assert len(found) == 4
    assert all(items is found[0] for items in found)
    assert len(merged) == 4


async def test_the_loop_goes_on_while_a_new_state_is_merged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(1, view=None)
    world.is_stored("a")
    world.snapshot = world._snapshot()
    source = world.source(CombinedFleetSource, [])
    began, end, merges = asyncio.Event(), threading.Event(), []
    loop, merge = asyncio.get_running_loop(), source._merge

    def held(*state: Any) -> Any:
        loop.call_soon_threadsafe(began.set)
        assert end.wait(10), "the loop stood still during the merge"
        merges.append(threading.current_thread())
        return merge(*state)

    monkeypatch.setattr(source, "_merge", held)
    readers = [asyncio.create_task(source()) for _ in range(3)]
    await began.wait()
    assert not any(reader.done() for reader in readers)
    end.set()
    first, *others = await asyncio.gather(*readers)
    assert all(other is first for other in others)
    assert len(merges) == 1 and merges[0] is not threading.current_thread()


async def test_a_reader_never_gets_a_server_that_was_withdrawn_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(1, view=None)
    for name in ("a", "b"):
        world.answers(name)
        world.probes[name] |= {"error": None, "tools": [{"name": "list"}]}
    source = world.source(CombinedFleetSource, [])
    assert {item.server for item in await source()} == {"a", "b"}
    world.is_gone("a")
    assert {item.server for item in await source()} == {"b"}
