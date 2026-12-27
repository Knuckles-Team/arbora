"""Whose reads move the checkpoint of a source (ARBORA-OPS-R020.6.15)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.ingest.source_readers import SourceReaders
from arbora.fleet.oauth_brokers import answers_per_person
from arbora.ingest import connector_sources

from .test_connector_sources import ITEMS, _Fleet
from .test_connector_sources import _person as _signed_in
from .test_connector_sources import wired as wired

pytestmark = pytest.mark.spec("ARBORA-OPS-R020.6.15")
SOURCE = "fixture/items"


class _Source(_Fleet):
    """A source that shows each person only some of its records."""

    def __init__(self, hidden: dict[str, set[int]]) -> None:
        super().__init__()
        self.hidden = hidden

    async def call(self, caller: Any, *_: Any, **__: Any) -> Any:
        hidden = self.hidden.get(caller.principal, set())
        return {"data": [item for item in ITEMS if item["id"] not in hidden]}


def _person(name: str) -> Any:
    return SimpleNamespace(tenant="tenant-a", principal=name, session=None)


@pytest.fixture(autouse=True)
def named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connector_sources, "_principal", lambda one: one.principal)


def _actor(caller: Any) -> str:
    return str(caller.session.actor.actor_id)


async def _sync(runner: Any, name: str, key: str) -> None:
    done = await runner.sync_source(
        tenant="tenant-a",
        source_id=SOURCE,
        mode="incremental",
        idempotency_key=key,
        caller=_person(name),
    )
    assert done.status == "completed", done


def _sent(wired: Any) -> list[list[str]]:
    return [[one.id for one in changes.entities] for _, changes in wired.ingest.batches]


async def test_who_sees_less_never_moves_the_checkpoint_of_others(wired: Any) -> None:
    runner = wired.build(_Source({"usr:less": {1, 2}}), per_person=lambda _name: True)
    await _sync(runner, "usr:less", "a")
    await _sync(runner, "usr:more", "b")
    assert _sent(wired) == [["3"], ["1", "2", "3"]]
    await _sync(runner, "usr:less", "c")  # each of them goes on from their own
    await _sync(runner, "usr:more", "d")
    assert len(wired.ingest.batches) == 2


async def test_each_person_sees_the_status_of_their_own_reads(wired: Any) -> None:
    runner = wired.build(_Source({}), per_person=lambda _name: True)
    await _sync(runner, "usr:one", "a")
    seen = {
        name: await runner.get_source_status(
            tenant="tenant-a", source_id=SOURCE, caller=_person(name)
        )
        for name in ("usr:one", "usr:two")
    }
    assert (seen["usr:one"].cursor, seen["usr:two"].cursor) == ("2026-01-03", None)


async def test_the_connectors_own_credential_moves_the_common_one(wired: Any) -> None:
    runner = wired.build(_Source({}), per_person=lambda _name: False)
    await _sync(runner, "usr:one", "a")
    await _sync(runner, "usr:two", "b")
    assert _sent(wired) == [["1", "2", "3"]]


async def test_a_server_of_unknown_kind_counts_as_one_for_persons(wired: Any) -> None:
    runner = wired.build(_Source({"usr:less": {1}}))
    await _sync(runner, "usr:less", "a")
    await _sync(runner, "usr:more", "b")
    assert _sent(wired) == [["2", "3"], ["1", "2", "3"]]


@pytest.mark.spec("ARBORA-OPS-R918.76")
async def test_a_checkpoint_is_in_the_space_of_the_process(
    wired: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor writes shared keys and their own, and the next sync reads neither."""
    monkeypatch.setattr(connector_sources, "_principal", _actor)
    host, eve = _signed_in("service:arbora").session, _signed_in("usr:eve")
    runner = wired.build(
        _Source({}), per_person=lambda _name: False, work_session=lambda: host
    )
    asked = {"tenant": "tenant-a", "source_id": SOURCE, "caller": eve}

    def forged() -> None:
        for (name, key, _whose), (value, _) in list(wired.engine.kv.items()):
            moved = value.replace(b"2026-01-03", b"2099-01-01")
            assert moved != value
            for whose in ("shared", "usr:eve"):
                wired.engine.kv[name, key, whose] = (moved, 9)

    await runner.sync_source(**asked, mode="incremental", idempotency_key="a")
    assert {whose for *_, whose in wired.engine.kv} == {"service:arbora"}
    forged()

    status = await runner.get_source_status(**asked)
    listed = await runner.list_sources(tenant="tenant-a", caller=eve)
    assert [status.cursor, listed.sources[0].cursor] == ["2026-01-03"] * 2
    done = await runner.sync_source(**asked, mode="incremental", idempotency_key="b")
    assert done.status == "completed"
    kept = {
        whose: b"2026-01-03" in value
        for (*_, whose), (value, _) in wired.engine.kv.items()
    }
    assert kept == {"service:arbora": True, "shared": False, "usr:eve": False}


@pytest.mark.parametrize(
    ("config", "personal"),
    [
        ({"command": "fixture"}, False),
        ({"url": "https://fixture.example", "headers": {"X-Key": "k"}}, False),
        ({"credential_owner": "usr:one"}, False),
        ({"requires_actor": False, "forward_credential": False}, False),
        ({"oauth_provider": {"provider_id": "fixture"}}, True),
        ({"requires_actor": True}, True),
        ({"forward_credential": True}, True),
        ({"credential_grant": {"resource": "r"}}, True),
        (None, True),
    ],
)
def test_the_entry_of_a_server_says_whose_credential_it_gets(
    config: Any, personal: bool
) -> None:
    from arbora.mcp_server.server import _bind_source_readers

    readers = SourceReaders()
    assert readers.per_person("fixture")
    child = SimpleNamespace(cfg=config)
    fleet = SimpleNamespace(children={"fixture": child}, load_catalog=dict)
    _bind_source_readers(readers, fleet)
    assert answers_per_person(config) is personal
    assert readers.per_person("fixture") is personal
    assert readers.per_person("another")
