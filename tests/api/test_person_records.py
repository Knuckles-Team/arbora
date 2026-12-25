"""What limits or proves something for a person is out of that person's reach (R918.74)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.person_records import PersonRecords, TenantRecords
from arbora.fleet.scaling.admission import AdmissionRecord, CapacityState
from arbora.fleet.scaling.admission_store import KvAdmissionStore
from arbora.usecase.run_gate import KvRunStore
from arbora.usecase.runs import UsecaseRunRecord, UsecaseRunState
from tests.api._lane_double import EngineDouble, context, with_process

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-OPS-R918.74")]


class KeySpace:
    """The keys of one identity, with the versions and pages of the engine."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], tuple[bytes, int]] = {}

    def client(self) -> EngineDouble:
        return EngineDouble(KvGet=self.get, KvCas=self.cas, KvScan=self.scan)

    def get(self, params: dict[str, Any]) -> Any:
        found = self.rows.get((params["namespace"], params["key"]))
        return None if found is None else {"value": found[0], "version": found[1]}

    def cas(self, params: dict[str, Any]) -> Any:
        at = (params["namespace"], params["key"])
        version = self.rows.get(at, (b"", 0))[1]
        if version != params["expected_version"]:
            return {"swapped": False, "version": version}
        self.rows[at] = (params["new"], version + 1)
        return {"swapped": True, "version": version + 1}

    def scan(self, params: dict[str, Any]) -> Any:
        """One row for each page, so a reader has to follow the cursor."""
        names = sorted(
            key
            for space, key in self.rows
            if space == params["namespace"]
            and key.startswith(params["prefix"])
            and key > params.get("cursor", "")
        )
        rows = [{**self.get({**params, "key": key}), "key": key} for key in names[:1]]
        return {"entries": rows, "next_cursor": names[0] if names[1:] else None}


def served(
    monkeypatch: pytest.MonkeyPatch, process: KeySpace, person: str = "alice"
) -> Any:
    own = context(KeySpace().client(), monkeypatch)
    own.caller.principal = person
    return with_process(own, process.client())


async def test_a_record_is_kept_by_the_process_and_named_after_the_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = KeySpace()
    alice = served(monkeypatch, process)
    records = PersonRecords(alice, "usecase-run")

    written = await records.swap("one", {"n": 1}, 0)

    assert (written.value, written.version) == ({"n": 1}, 1)
    assert await records.read("one") == written
    assert alice.client.sent == []  # nothing in the space of the person
    opened = alice.operation_services.runtime.opened
    assert opened == [
        ("tenant-a", frozenset({"kv:write"})),
        ("tenant-a", frozenset({"kv:read"})),
    ]
    ((_space, key),) = process.rows
    assert "alice" not in key and key.endswith("/one")


async def test_another_person_has_records_of_their_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = KeySpace()
    alice = PersonRecords(served(monkeypatch, process), "usecase-run")
    bob = PersonRecords(served(monkeypatch, process, "bob"), "usecase-run")
    for name in ("one", "two"):
        await alice.swap(name, {"of": "alice"}, 0)
    await bob.swap("one", {"of": "bob"}, 0)

    assert (await bob.read("two")).value is None
    assert set(await alice.each()) == {"one", "two"}
    assert [kept.value for kept in (await bob.each()).values()] == [{"of": "bob"}]


async def test_a_write_over_a_newer_record_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = PersonRecords(served(monkeypatch, KeySpace()), "usecase-run")
    await records.swap("one", {"n": 1}, 0)
    lost = await records.swap("one", {"n": 2}, 0)
    assert (lost.value, lost.version) == (None, 1)
    assert (await records.read("one")).value == {"n": 1}


@pytest.mark.parametrize("kind", [PersonRecords, TenantRecords])
async def test_without_a_process_identity_nothing_falls_back_to_the_person(
    monkeypatch: pytest.MonkeyPatch, kind: Any
) -> None:
    bare = context(KeySpace().client(), monkeypatch)
    with pytest.raises(OperationRefused) as refused:
        await kind(bare, "usecase-run").swap("one", {"n": 1}, 0)
    assert refused.value.code == "UNAVAILABLE"
    assert bare.client.sent == []


async def test_an_admission_is_read_back_as_it_was_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = KeySpace()
    store = KvAdmissionStore(served(monkeypatch, process))
    held = AdmissionRecord("a1", "ep", "chat", 2, 2, CapacityState.ADMITTED)
    assert await store.put(held, held.version - 1)
    assert not await store.put(held, held.version - 1)
    assert await store.get("a1") == held
    assert await store.holding("ep") == [held]
    assert await store.holding("other") == []
    assert await store.get("a2") is None


async def test_the_person_can_not_move_the_state_of_the_own_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An entry in the person's own space, as the memory operations write it, is not read."""
    process = KeySpace()
    alice = served(monkeypatch, process)
    record = UsecaseRunRecord(
        tenant="tenant-a",
        run_id="run-1",
        case_id="case",
        phases=2,
        state=UsecaseRunState.AWAITING_APPROVAL,
        phase=1,
    )
    kept = await KvRunStore().put(alice, record)
    forged = json.dumps({"state": "answered"}).encode()
    for key in ("run-1", "usecase-run/run-1", next(iter(process.rows))[1]):
        for space in ("memory", "usecase-run"):
            address = {"namespace": space, "key": key, "expected_version": 0}
            await alice.client._send("KvCas", {**address, "new": forged}, "g")
    assert await KvRunStore().get(alice, "run-1") == kept
