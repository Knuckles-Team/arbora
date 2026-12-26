"""A pause is the run's durable record: it survives restarts and ends with the run (ARBORA-CAPACITY-R756).

The sessions here are stand-ins and no engine judges them: these tests prove the sequence and
no right. The rights are proven in ``tests/scenarios/test_agent_graph_real_boot.py``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import work_items
from arbora.run_pauses import PausedRunEnded, RunPauses
from tests.fleet.test_running_agents_read import (
    Identity,
    WorkItemStore,
    _item,
    _noop_session,
)

TENANT = "t1"
CLAIM = {
    "lease_holder_ref": "w",
    "lease_epoch": 1,
    "fencing_token": 7,
    "tenant": TENANT,
}


def _copy_of(rows: Any, item_id: str) -> dict[str, Any] | None:
    copies = [
        {**row, "metadata": dict(row["metadata"])}
        for row in rows
        if row["work_item_id"] == item_id
    ]
    return copies[0] if copies else None


class DurableStore(WorkItemStore):
    """The WorkItem records of the engine: they outlive every process that reads them."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        super().__init__({TENANT: rows})
        self.lease_kept = True
        self.renewals = 0

    def _row(self, item_id: str) -> dict[str, Any]:
        return next(r for r in self.rows[TENANT] if r["work_item_id"] == item_id)

    def get(self, *, tenant, work_item_id):
        return _copy_of(self.rows[TENANT], work_item_id)

    def cas_metadata(self, **kw):
        row = self._row(kw["work_item_id"])
        if row["status"] not in kw["expected_status"] or row["metadata"] != kw.get(
            "expected_metadata"
        ):
            return {"outcome": "conflict"}
        row["metadata"] = dict(kw["set_metadata"])
        return {"outcome": "applied"}

    def renew(self, **kw):
        self.renewals += 1
        return {"renewed": self.lease_kept}

    def cancel(self, **kw):
        self._row(kw["work_item_id"])["status"] = "cancelled"
        return {"outcome": "cancelled"}

    def commit_result(self, **kw):
        self._row(kw["work_item_id"])["status"] = kw["outcome"]
        return {"outcome": kw["outcome"]}


def _run(item_id: str = "w1") -> Any:
    session = SimpleNamespace(actor=SimpleNamespace(actor_id="alice"))
    names = {"run_id": f"run-{item_id}", "work_item_id": item_id}
    return SimpleNamespace(**names, claim=CLAIM, session=session)


@pytest.fixture
def store(monkeypatch) -> DurableStore:
    monkeypatch.setattr(
        work_items, "_session", lambda: SimpleNamespace(tenant=TENANT, owner="alice")
    )
    return DurableStore(
        [_item("w1", "alice", "running"), _item("w2", "alice", "running")]
    )


def _engine(store: DurableStore) -> Any:
    return SimpleNamespace(work_items=store)


def _pauses(store: DurableStore) -> RunPauses:
    """A fresh holder: what a restarted or another replica's process builds."""
    return RunPauses(lambda: _engine(store), poll_s=0.01)


async def _waits(task: asyncio.Task) -> bool:
    await asyncio.sleep(0.1)
    return not task.done()


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_pause_survives_a_restart_and_holds_until_resumed(store) -> None:
    assert work_items.write_pause(_engine(store), "w1", paused=True)
    for _restart in range(2):  # every new holder is a fresh process or replica
        held = asyncio.ensure_future(_pauses(store).hold(_run()))
        assert await _waits(held)
        held.cancel()
    other = asyncio.ensure_future(_pauses(store).hold(_run("w2")))
    await asyncio.wait_for(other, 1)  # a run that is not paused passes at once
    held = asyncio.ensure_future(_pauses(store).hold(_run()))
    assert await _waits(held)
    assert work_items.write_pause(_engine(store), "w1", paused=False)
    await asyncio.wait_for(held, 1)
    kept = store.get(tenant=TENANT, work_item_id="w1")
    assert work_items.pauses_of(kept) == {}


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_paused_run_renews_its_lease_and_stops_loudly_when_it_loses_it(
    store,
) -> None:
    work_items.write_pause(_engine(store), "w1", paused=True)
    held = asyncio.ensure_future(_pauses(store).hold(_run()))
    await asyncio.sleep(0.15)
    assert store.renewals >= 2 and not held.done()
    store.lease_kept = False  # the claim was lost: the run does not carry on silently
    with pytest.raises(PausedRunEnded, match="lost its claim"):
        await asyncio.wait_for(held, 1)


@pytest.mark.spec("ARBORA-CAPACITY-R752.4")
async def test_a_pause_that_nobody_ends_ends_the_run_with_its_own_reason(store) -> None:
    from arbora.run_pauses import PausedTooLong, RunPauses

    engine = _engine(store)
    work_items.write_pause(engine, "w1", paused=True)
    pauses = RunPauses(lambda: engine, poll_s=0.01, max_s=0.05)
    with pytest.raises(PausedTooLong) as ended:
        await asyncio.wait_for(pauses.hold(_run()), 2)
    assert ended.value.reason == "PAUSED_TOO_LONG"


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_paused_run_keeps_no_model_slot_from_others(store) -> None:
    from pydantic_ai.messages import ModelRequest
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.test import TestModel

    from arbora.api.domain.fleet.throttle_service import ModelCapacity
    from arbora.fleet.gated_model import ModelDoor
    from arbora.fleet.model_slots import ModelObservations, ModelSlots

    class OneSlot:
        async def limit_for(self, endpoint):
            return ModelCapacity(1, "closed", 1)

    gate: Any = OneSlot()
    slots = ModelSlots(gate, ModelObservations())
    running = {"run": _run("w1")}

    def model(run_key: str) -> Any:
        door = ModelDoor(slots, _pauses(store), lambda: running[run_key])
        return door("ep", TestModel())

    running["other"] = _run("w2")
    work_items.write_pause(_engine(store), "w1", paused=True)
    ask = [ModelRequest.user_text_prompt("hi")]
    paused = asyncio.ensure_future(
        model("run").request(ask, None, ModelRequestParameters())
    )
    await asyncio.sleep(0.05)
    assert not paused.done()
    # The only slot is free: the paused run never took it.
    await asyncio.wait_for(
        model("other").request(ask, None, ModelRequestParameters()), 1
    )
    work_items.write_pause(_engine(store), "w1", paused=False)
    await asyncio.wait_for(paused, 1)


@pytest.mark.spec("ARBORA-CAPACITY-R756")
@pytest.mark.parametrize("ending", ["finished", "failed", "stopped"])
async def test_a_held_run_ends_with_its_item_and_the_read_no_longer_lists_it(
    store, ending
) -> None:
    engine = _engine(store)
    work_items.write_pause(engine, "w1", paused=True)
    held = asyncio.ensure_future(_pauses(store).hold(_run()))
    assert await _waits(held)
    if ending == "stopped":
        assert work_items.cancel_work_item(engine, "w1")
    else:
        work_items.commit_result(
            engine,
            "w1",
            CLAIM,
            outcome="succeeded" if ending == "finished" else "failed",
        )
    with pytest.raises(PausedRunEnded, match="ended while paused"):
        await asyncio.wait_for(held, 1)
    # The record is not touched by the commit or cancel; no reader lists a terminal item.
    assert store.get(tenant=TENANT, work_item_id="w1")["status"] != "running"


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_run_reclaimed_after_its_lease_expired_stays_paused(store) -> None:
    work_items.write_pause(_engine(store), "w1", paused=True)
    store._row("w1")["status"] = "leased"  # the lease expired and was reclaimed anew
    reclaimed = asyncio.ensure_future(_pauses(store).hold(_run()))
    assert await _waits(reclaimed)
    reclaimed.cancel()


@pytest.mark.spec("ARBORA-CAPACITY-R756")
def test_a_commit_the_fence_refuses_leaves_the_pause_of_the_live_holder(store) -> None:
    class Fenced(DurableStore):
        def commit_result(self, **kw):
            return {"outcome": "fenced"}

        def cancel(self, **kw):
            return {"outcome": "refused"}

    fenced = Fenced([_item("w1", "alice", "running")])
    engine = _engine(fenced)
    work_items.write_pause(engine, "w1", paused=True)
    assert (
        work_items.commit_result(engine, "w1", CLAIM, outcome="succeeded") == "fenced"
    )
    assert not work_items.cancel_work_item(engine, "w1")
    assert (
        work_items.paused_at(fenced.get(tenant=TENANT, work_item_id="w1")) is not None
    )


@pytest.mark.spec("ARBORA-CAPACITY-R756")
def test_a_commit_succeeds_while_the_metadata_keeps_changing(store) -> None:
    class Busy(DurableStore):
        def cas_metadata(self, **kw):
            return {"outcome": "conflict"}

    busy = Busy([_item("w1", "alice", "running")])
    assert (
        work_items.commit_result(_engine(busy), "w1", CLAIM, outcome="succeeded")
        == "committed"
    )
    assert busy.get(tenant=TENANT, work_item_id="w1")["status"] == "succeeded"


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_an_item_that_returns_to_ready_for_a_retry_is_paused_again_when_held(
    store,
) -> None:
    engine = _engine(store)
    work_items.write_pause(engine, "w1", paused=True)
    store._row("w1")["status"] = "ready"  # deferred for a retry
    assert work_items.paused_at(store.get(tenant=TENANT, work_item_id="w1")) is not None
    store._row("w1")["status"] = "leased"  # claimed again
    retried = asyncio.ensure_future(_pauses(store).hold(_run()))
    assert await _waits(retried)
    assert work_items.write_pause(engine, "w1", paused=False)
    await asyncio.wait_for(retried, 1)


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_model_call_outside_a_native_run_passes(store) -> None:
    await asyncio.wait_for(_pauses(store).hold(None), 1)
    await asyncio.wait_for(RunPauses(lambda: None, poll_s=0.01).hold(_run()), 1)


class Flaky(DurableStore):
    """Reads that fail while ``failing`` is set, as a transient engine error does."""

    failing = False

    def _guarded(self, read, kw):
        if self.failing:
            raise OSError("engine read failed")
        return read(**kw)

    def get(self, **kw):
        return self._guarded(super().get, kw)


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_one_failed_read_does_not_stop_a_run_nobody_paused(monkeypatch) -> None:
    monkeypatch.setattr(
        work_items, "_session", lambda: SimpleNamespace(tenant=TENANT, owner="alice")
    )
    flaky = Flaky([_item("w1", "alice", "running")])
    flaky.failing = True
    # Every attempt fails and nothing is known paused: the request goes on.
    await asyncio.wait_for(_pauses(flaky).hold(_run()), 2)


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_run_known_paused_keeps_holding_while_its_read_fails(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        work_items, "_session", lambda: SimpleNamespace(tenant=TENANT, owner="alice")
    )
    flaky = Flaky([_item("w1", "alice", "running")])
    pauses = _pauses(flaky)
    work_items.write_pause(_engine(flaky), "w1", paused=True)
    held = asyncio.ensure_future(pauses.hold(_run()))
    assert await _waits(held)  # read as paused: now known
    flaky.failing = True
    await asyncio.sleep(0.3)
    assert (
        not held.done()
    )  # never continues on a pause it knows, whatever the read does
    flaky.failing = False
    work_items.write_pause(_engine(flaky), "w1", paused=False)
    await asyncio.wait_for(held, 2)


@pytest.mark.spec("ARBORA-CAPACITY-R756")
def test_a_pause_write_that_loses_every_race_refuses_and_a_foreign_item_is_not_written(
    store,
) -> None:
    class Racing(DurableStore):
        def cas_metadata(self, **kw):
            return {"outcome": "conflict"}

    racing = Racing([_item("w1", "alice", "running")])
    with pytest.raises(RuntimeError, match="changed under every attempt"):
        work_items.write_pause(_engine(racing), "w1", paused=True)
    assert work_items.paused_at(racing.get(tenant=TENANT, work_item_id="w1")) is None
    store._row("w2")["status"] = "succeeded"
    assert work_items.write_pause(_engine(store), "w2", paused=True) is False


_ = (Identity, _noop_session)
