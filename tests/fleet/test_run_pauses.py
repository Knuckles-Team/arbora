"""A pause is the run's durable record: it survives restarts and ends with the run (ARBORA-CAPACITY-R756)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import work_items
from arbora.fleet.run_pauses import PausedRunEnded, RunPauses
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


class DurableStore(WorkItemStore):
    """The WorkItem records of the engine: they outlive every process that reads them."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        super().__init__({TENANT: rows})
        self.lease_kept = True
        self.renewals = 0

    def _row(self, item_id: str) -> dict[str, Any]:
        return next(r for r in self.rows[TENANT] if r["work_item_id"] == item_id)

    def get(self, *, tenant, work_item_id):
        row = self._row(work_item_id)
        return {**row, "metadata": dict(row["metadata"])}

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
        return {"status": "cancelled"}

    def commit_result(self, **kw):
        self._row(kw["work_item_id"])["status"] = kw["outcome"]
        return {"status": kw["outcome"]}


def _run(item_id: str = "w1") -> Any:
    return SimpleNamespace(run_id=f"run-{item_id}", work_item_id=item_id, claim=CLAIM)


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
    assert (
        work_items.PAUSE_KEY
        not in store.get(tenant=TENANT, work_item_id="w1")["metadata"]
    )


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


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_paused_run_keeps_no_model_slot_from_others(store) -> None:
    from pydantic_ai.messages import ModelRequest
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.test import TestModel

    from arbora.api.domain.fleet.throttle_service import ModelCapacity
    from arbora.fleet.gated_model import GatedModel
    from arbora.fleet.model_slots import ModelObservations, ModelSlots

    class OneSlot:
        async def limit_for(self, endpoint):
            return ModelCapacity(1, "closed", 1)

    slots = ModelSlots(OneSlot(), ModelObservations())
    running = {"run": _run("w1")}

    def model(run_key: str) -> GatedModel:
        return GatedModel(
            TestModel(),
            endpoint="ep",
            slots=slots,
            pauses=_pauses(store),
            run_of=lambda: running[run_key],
        )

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
async def test_a_pause_ends_with_its_run_and_leaves_no_record(store, ending) -> None:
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
    row = store.get(tenant=TENANT, work_item_id="w1")
    assert work_items.PAUSE_KEY not in row["metadata"]
    assert work_items.paused_at(row) is None


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_run_reclaimed_after_its_lease_expired_stays_paused_then_ends_clean(
    store,
) -> None:
    engine = _engine(store)
    work_items.write_pause(engine, "w1", paused=True)
    store._row("w1")["status"] = "leased"  # the lease expired and was reclaimed anew
    reclaimed = asyncio.ensure_future(_pauses(store).hold(_run()))
    assert await _waits(reclaimed)
    reclaimed.cancel()
    work_items.commit_result(engine, "w1", CLAIM, outcome="failed")  # expiry ends it
    assert (
        work_items.PAUSE_KEY
        not in store.get(tenant=TENANT, work_item_id="w1")["metadata"]
    )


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
