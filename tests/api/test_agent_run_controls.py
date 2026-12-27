"""A person pauses and resumes a running agent through served operations (ARBORA-CAPACITY-R756)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora import work_items
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import agents
from arbora.api.ops.ports import OperationPorts
from arbora.api.registry import Effect, Idempotency
from arbora.core.run_graph import PARENT_KEY
from arbora.fleet.running_agents import EngineRunningAgents
from arbora.security.actor_context import SessionUse
from tests.api._knowledge_support import NO_OP
from tests.fleet.test_run_pauses import TENANT, DurableStore
from tests.fleet.test_running_agents_read import Identity, _item, _noop_session


@pytest.fixture(autouse=True)
def _composition(monkeypatch):
    from arbora.api.ops import ports

    monkeypatch.setattr(ports, "PORTS_BINDING", "operation_ports")
    monkeypatch.setattr("arbora.fleet.running_agents.use_session", _noop_session)
    monkeypatch.setattr(
        work_items, "_session", lambda: SimpleNamespace(tenant=TENANT, owner="alice")
    )

    async def no_leases(context, method, params, **_):
        return {"leases": [], "next_cursor": None}

    monkeypatch.setattr("arbora.fleet.running_agents.engine_send_as_process", no_leases)


def _context(store: DurableStore, owner: str = "alice"):
    session = SimpleNamespace(tenant=TENANT, owner=owner)
    identity: Any = Identity()
    ports = OperationPorts(running_agents=EngineRunningAgents(), run_identity=identity)
    return SimpleNamespace(
        caller=SimpleNamespace(tenant=TENANT, session=session),
        services={
            "task_plan_work_engine": SimpleNamespace(work_items=store),
            "operation_ports": ports,
        },
    )


async def _call(context, op_id: str, run_id: str):
    op: Any = SimpleNamespace(id=op_id)
    out = await agents.handle_run_control(context, {"run_id": run_id}, op)
    return out["value"]


async def _states(context) -> dict[str, str]:
    from arbora.api.ops import capacity

    out = await capacity.handle_running_agents(context, {}, NO_OP)
    return {a["run_id"]: a["state"] for a in out["value"]["agents"]}


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_pause_and_resume_change_the_next_read_and_refuse_wrong_transitions() -> (
    None
):
    store = DurableStore([_item("w1", "alice", "running")])
    context = _context(store)
    assert await _call(context, "agents.tasks.pause", "run-w1") == {
        "run_id": "run-w1",
        "state": "paused",
    }
    assert await _states(context) == {"run-w1": "paused"}
    # A second replica reads the same record.
    assert await _states(_context(store)) == {"run-w1": "paused"}
    with pytest.raises(OperationRefused) as again:
        await _call(context, "agents.tasks.pause", "run-w1")
    assert again.value.code == "CONFLICT"
    assert (await _call(context, "agents.tasks.resume", "run-w1"))["state"] == "running"
    assert await _states(context) == {"run-w1": "running"}
    with pytest.raises(OperationRefused) as idle:
        await _call(context, "agents.tasks.resume", "run-w1")
    assert idle.value.code == "CONFLICT"


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_retried_run_is_shown_paused_once_held_again_and_can_be_resumed() -> (
    None
):
    store = DurableStore([_item("w1", "alice", "running")])
    context = _context(store)
    await _call(context, "agents.tasks.pause", "run-w1")
    store.rows[TENANT][0]["status"] = "ready"  # back to pending for a retry
    assert await _states(context) == {}
    store.rows[TENANT][0]["status"] = "leased"  # held again
    assert await _states(context) == {"run-w1": "paused"}
    assert (await _call(context, "agents.tasks.resume", "run-w1"))["state"] == "running"


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_foreign_or_ended_run_is_not_found_and_is_never_written() -> None:
    store = DurableStore(
        [_item("w1", "bob", "running"), _item("w2", "alice", "succeeded")]
    )
    context = _context(store)
    for op_id in ("agents.tasks.pause", "agents.tasks.resume"):
        for run_id in ("run-w1", "run-w2", "run-none"):
            with pytest.raises(OperationRefused) as refused:
                await _call(context, op_id, run_id)
            assert refused.value.code == "NOT_FOUND"
            assert refused.value.details == {"resource": "agent"}  # no existence hint
    assert all(work_items.paused_at(r) is None for r in store.rows[TENANT])


class _OwnRowsOnly:
    """The engine before one person: it shows them no run of anybody else."""

    def __init__(self, store: DurableStore, person: str) -> None:
        self._store, self._person = store, person

    def get(self, **asked: Any) -> Any:
        row = self._store.get(**asked)
        return row if work_items.owner_ref_of(row) == f"owner:{self._person}" else None

    def list(self, *, metadata_match: dict[str, str], **asked: Any) -> Any:
        assert metadata_match["a2a_owner_ref"] == f"owner:{self._person}"
        return self._store.list(metadata_match=metadata_match, **asked)


@pytest.mark.spec("ARBORA-CAPACITY-R756.6")
@pytest.mark.parametrize("run_id", ["run-w1", "plan-7"], ids=["task", "record"])
@pytest.mark.parametrize("scopes", [{"ops:admin"}, set()])
async def test_only_an_administrator_pauses_a_run_the_engine_hides_from_them(
    scopes: set[str], run_id: str
) -> None:
    """The id of the run names its record, or stands only in the record."""
    store = DurableStore([_item("w1", "alice", "running", a2a_run_id=run_id)])
    context = _context(store, "chief")
    session = context.caller.session
    session.scopes = frozenset(scopes)
    session.actor = SimpleNamespace(used_by=SessionUse.REQUEST)
    context.services["task_plan_work_engine"] = SimpleNamespace(
        work_items=_OwnRowsOnly(store, "chief"),
        run_notes=lambda: SimpleNamespace(work_items=store),
    )
    if not scopes:
        with pytest.raises(OperationRefused) as refused:
            await _call(context, "agents.tasks.pause", run_id)
        assert refused.value.code == "NOT_FOUND"
        return
    paused = await _call(context, "agents.tasks.pause", run_id)
    assert paused == {"run_id": run_id, "state": "paused"}
    assert await _states(_context(store)) == {run_id: "paused"}


@pytest.mark.spec("ARBORA-CAPACITY-R756")
def test_the_controls_are_registered_as_audited_idempotent_writes_and_no_prioritise() -> (
    None
):
    from arbora.api.ops.registry_factory import get_registry

    registry = get_registry()
    for op_id in ("agents.tasks.pause", "agents.tasks.resume"):
        op = registry[op_id]
        assert op.effect is Effect.WRITE and op.idempotency is Idempotency.KEY_REQUIRED
        assert op.audit.name == "EVENT"
    # Re-prioritising needs the engine admission queue; it is not served.
    assert registry.get("agents.tasks.prioritise") is None


@pytest.mark.spec("ARBORA-CAPACITY-R756.1.1")
async def test_a_run_is_paused_by_its_own_record_and_no_list_is_read(
    monkeypatch,
) -> None:
    first = _item("w1", "alice", "running")
    below = _item("w2", "alice", "running", **{PARENT_KEY: {"run_id": "run-w1"}})
    store = DurableStore([first, below])

    def no_list(**_: Any) -> Any:
        raise AssertionError("a pause reads no list of runs")

    monkeypatch.setattr(store, "list", no_list)
    paused = await _call(_context(store), "agents.tasks.pause", "run-w2")
    assert paused == {"run_id": "run-w2", "state": "paused"}
    kept = store.get(tenant=TENANT, work_item_id="w1")
    assert set(work_items.pauses_of(kept)) == {"w2"}
