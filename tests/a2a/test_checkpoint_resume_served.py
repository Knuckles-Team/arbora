"""A run interrupted mid-run is reclaimed and resumed (ARBORA-A2A-R001.2, R001.2.2).

The host dies after two of three steps. A restarted host (new authority, new event
log, new executor over the same engine) reclaims the expired lease, resumes from
``EngineHostCheckpoint`` under the run's delegation, and the client resubscribes
from its cursor. A revoked delegation fails the run with a final ``failed`` event.
Time is the injected clock; nothing sleeps.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.checkpoint import EngineHostCheckpoint
from arbora.a2a.event_log import A2AEventLog, A2AEventStreams
from arbora.a2a.run_delegation import EngineRunDelegations
from arbora.a2a.run_reclaim import A2ARunReclaimConsumer, ExpiredLeaseCandidates
from arbora.api.domain.a2a.models import A2AMessage, A2ARouteDecision, A2ATextPart
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.actor_context import SessionUse
from arbora.security.session import use_session
from arbora.work_items import RUN_HOLD_SECONDS
from tests.a2a._agent_run_delegation import (
    DelegationStore,
    LinkedPrincipals,
    ReclaimWorkItems,
    install_agent_run_models,
)
from tests.a2a.test_checkpoint_store import Engine as CheckpointEngine
from tests.a2a.test_event_log import StepClock
from tests.a2a.test_operation_bridge import session
from tests.test_agents_run_end_to_end import FakeEngine

STEPS = ("fetch", "write", "notify")
#: A fixed epoch instant: the test clock never reads the wall clock.
START = 1_900_000_000.0


class HostDied(BaseException):
    """The host process is gone: nothing after this point runs or commits."""


class SteppedExecutor:
    """A run of three side-effecting steps that checkpoints after each one."""

    def __init__(self, checkpoints: CheckpointEngine, die_after: str | None) -> None:
        self.checkpoints = checkpoints
        self.die_after = die_after
        self.effects: list[str] = []
        self.requests: list[Any] = []
        self.sessions: list[Any] = []

    async def execute_agent(self, request: Any, *, session: Any) -> Any:
        self.requests.append(request)
        self.sessions.append(session)
        owner = agent_runs.current_native_run(request)
        assert owner is not None
        port = EngineHostCheckpoint(self.checkpoints, owner)
        done: list[str] = json.loads(await port.restore() or "[]")
        for step in STEPS:
            if step in done:
                continue
            self.effects.append(step)
            done.append(step)
            await port.save(json.dumps(done))
            if step == self.die_after:
                raise HostDied()
        return SimpleNamespace(
            run_id=request.run_id, output="all steps done", usage=None
        )


class Host:
    """One host process: its own authority, event log and executor."""

    def __init__(
        self,
        engine: FakeEngine,
        store: DelegationStore,
        checkpoints: CheckpointEngine,
        die_after: str | None,
        clock: Any,
        delegation_reader: Any = "store",
    ) -> None:
        self.executor = SteppedExecutor(checkpoints, die_after)
        self.log = A2AEventLog(
            lambda: engine, clock=StepClock(), config=RuntimeConfig()
        )
        self.authority = WorkItemA2AAuthority(
            lambda: engine,
            origins=RunOriginRegistry(),
            executor=self.executor,
            events=self.log,
            delegations=EngineRunDelegations(store.send),
            principals=LinkedPrincipals(),
            delegation_reader=store.read
            if delegation_reader == "store"
            else delegation_reader,
            clock=clock,
            config=RuntimeConfig(),
        )


class Clock:
    """The injected clock: it moves only when the test moves it."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def lenient_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Decode the checkpoint double's answers without the engine's full work-item view."""
    import medulla.generated.coordination as coordination

    def get(result: Any) -> Any:
        payload = result.payload if hasattr(result, "payload") else result
        return None if payload is None else SimpleNamespace(**payload)

    monkeypatch.setattr(coordination, "decode_get_run_checkpoint", get)


def _world(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, ...]:
    install_agent_run_models(monkeypatch)
    store = DelegationStore()
    engine = FakeEngine()
    engine.work_items = ReclaimWorkItems(store)
    return engine, store, CheckpointEngine(), Clock()


def _message() -> A2AMessage:
    return A2AMessage(
        role="user", parts=[A2ATextPart(text="do three steps")], message_id="m-1"
    )


async def _interrupted_run(host: Host) -> str:
    """Admit a run and kill the host after its second step; answer the task id."""
    with pytest.raises(HostDied):
        await host.authority.dispatch(
            message=_message(),
            idempotency_key="resume-1",
            decision=A2ARouteDecision(agent_name="helper", selection_mode="named"),
        )
    [item] = host.authority._engine()[1].work_items.rows.values()
    return str(item["work_item_id"]).removeprefix("workitem:orchestrator:")


async def _projected(host: Host, task_id: str) -> str | None:
    """The ``tasks/get`` state of the caller's task."""
    item = await host.authority.owned_item(task_id)
    if item is None:
        return None
    return str(host.authority.project_held(item, task_id=task_id).status.state)


def _consumer(
    host: Host, engine: FakeEngine, clock: Clock, who: Any, *, resumes: bool = True
) -> Any:
    return A2ARunReclaimConsumer(
        authority=host.authority,
        candidates=ExpiredLeaseCandidates(lambda: engine, lambda: [who], clock=clock),
        clock=clock,
        work_engine_provider=lambda: engine,
        resumes=resumes,
    )


@pytest.mark.spec("ARBORA-A2A-R001.2", "ARBORA-A2A-R001.2.2")
def test_run_resumes_after_restart_with_same_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, store, checkpoints, clock = _world(monkeypatch)
    who = session(frozenset({"kg:read", "kg:write"}))

    async def scenario() -> dict[str, Any]:
        with use_session(who):
            first = Host(engine, store, checkpoints, "write", clock)
            task_id = await _interrupted_run(first)
            item_id = f"workitem:orchestrator:{task_id}"
            row = engine.work_items.rows[item_id]
            # The delegation was recorded at admission and the item names it.
            delegation_id = row["metadata"]["delegation_id"]
            record = store.records[delegation_id]
            assert record["kind"] == "agent_run" and record["run_id"] == task_id
            assert record["expires_at"] > row["lease_expires_at_ms"]
            before = row["metadata"]["a2a_event_seq"]
            # Before the lease lapses nothing is reclaimed.
            second = Host(engine, store, checkpoints, None, clock)
            consumer = _consumer(second, engine, clock, who)
            assert await consumer.run_once() == []
            clock.now = START + RUN_HOLD_SECONDS + 1
            outcomes = await consumer.run_once()
            streams = A2AEventStreams(second.log, second.authority)
            whole = await streams.resume_from_cursor(task_id, 0)
            rest = await streams.resume_from_cursor(task_id, before)
            assert whole is not None and rest is not None
            whole_events = await whole.batch()
            rest_events = await rest.batch()
            task = await _projected(second, task_id)
            return {
                "outcomes": outcomes,
                "first": first.executor.effects,
                "second": second.executor.effects,
                "before": before,
                "whole": whole_events,
                "rest": rest_events,
                "state": task,
                "status": engine.work_items.rows[item_id]["status"],
            }

    out = asyncio.run(scenario())

    assert [o.outcome for o in out["outcomes"]] == ["resumed"]
    # No side effect repeats: the second host performs only the missing step.
    assert out["first"] == ["fetch", "write"]
    assert out["second"] == ["notify"]
    assert out["status"] == "succeeded" and out["state"] == "completed"
    # The cursor is gap-free across the restart and `working` is sent once.
    seqs = [e["event_seq"] for e in out["whole"]]
    assert seqs == list(range(1, len(seqs) + 1))
    states = [e["state"] for e in out["whole"] if e["kind"] == "status-update"]
    assert states == ["working", "completed"]
    assert out["whole"][-1]["final"] is True
    # A client that saw the first event gets exactly the remaining ones.
    assert out["rest"] == out["whole"][out["before"] :]


def _resumed_by_its_person(
    monkeypatch: pytest.MonkeyPatch, before: Any
) -> tuple[Any, dict[str, Any]]:
    """The host that goes on with a run, for its person with more rights than at the start.

    ``before`` changes the delegation before the run goes on. The engine ends the hold.
    """
    engine, store, checkpoints, clock = _world(monkeypatch)
    few = session(frozenset({"kg:read", "kg:write"}))
    more = session(frozenset({"kg:read", "kg:write", "mcp:delegate", "ops:admin"}))

    async def scenario() -> tuple[Any, dict[str, Any]]:
        with use_session(few):
            await _interrupted_run(Host(engine, store, checkpoints, "write", clock))
        [row] = engine.work_items.rows.values()
        row["lease_expires_at_ms"] = 0
        before(store, row["metadata"]["delegation_id"])
        after = Host(engine, store, checkpoints, None, clock)
        with use_session(more):
            await after.authority.runs.run_again(engine, row, session=more, ends=False)
        return after, row

    return asyncio.run(scenario())


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
def test_a_run_that_its_person_resumes_keeps_the_rights_of_its_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, row = _resumed_by_its_person(monkeypatch, lambda _store, _id: None)
    assert row["status"] == "succeeded" and host.executor.effects == list(STEPS)
    [own] = host.executor.sessions
    assert own.scopes == {"kg:read", "kg:write"}
    # Nobody looks at what it does, so no switch of the person covers its calls.
    assert own.actor.used_by is SessionUse.TAKEN_UP


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
def test_a_resumed_run_without_its_permission_ends_and_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reassign(store: Any, delegation_id: str) -> None:
        store.reassign(delegation_id, "somebody-else")

    host, row = _resumed_by_its_person(monkeypatch, reassign)
    assert not host.executor.effects
    task = host.authority.project_held(
        row, task_id=row["work_item_id"].rpartition(":")[2]
    )
    assert task.status.state == "failed"
    assert task.metadata["arbora"]["errorCode"] == "DELEGATION_REVOKED"


# spec: ARBORA-A2A-R001.2.2.4
@pytest.mark.spec("ARBORA-A2A-R001.2.2.4")
@pytest.mark.parametrize("claimed", [True, False])
def test_a_run_that_a_restart_cut_off_ends_and_says_so(
    monkeypatch: pytest.MonkeyPatch, claimed: bool
) -> None:
    """Nothing is repeated, and the task names the reason, claimed before or never."""
    engine, store, checkpoints, clock = _world(monkeypatch)
    who = session(frozenset({"kg:read", "kg:write"}))

    async def scenario() -> tuple[Any, ...]:
        with use_session(who):
            first = Host(engine, store, checkpoints, "write", clock)
            task_id = await _interrupted_run(first)
            row = engine.work_items.rows[f"workitem:orchestrator:{task_id}"]
            if not claimed:
                row.update(status="ready", updated_at_ms=int(START * 1000))
                row.pop("lease_expires_at_ms")
            second = Host(engine, store, checkpoints, None, clock)
            consumer = _consumer(second, engine, clock, who, resumes=False)
            assert await consumer.run_once() == []
            clock.now = START + RUN_HOLD_SECONDS + 1
            outcomes = await consumer.run_once()
            again = await consumer.run_once()
            item = await second.authority.owned_item(task_id)
            assert item is not None
            task = second.authority.project_held(item, task_id=task_id)
            stream = await A2AEventStreams(
                second.log, second.authority
            ).resume_from_cursor(task_id, 0)
            assert stream is not None
            return outcomes, again, second.executor.effects, task, await stream.batch()

    outcomes, again, effects, task, events = asyncio.run(scenario())
    assert [o.outcome for o in outcomes] == ["interrupted"]
    assert (again, effects) == ([], [])
    assert task.status.state == "failed"
    assert task.metadata["arbora"]["errorCode"] == "RUN_INTERRUPTED"
    assert (events[-1]["state"], events[-1]["final"]) == ("failed", True)
    said = events[-1]["message"]["parts"][0]["text"]
    assert "start it again" in said and "approval" in said


@pytest.mark.spec("ARBORA-A2A-R001.2", "ARBORA-A2A-R001.2.2")
def test_revoked_delegation_fails_the_run_with_a_final_failed_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, store, checkpoints, clock = _world(monkeypatch)
    who = session(frozenset({"kg:read", "kg:write"}))

    async def scenario() -> dict[str, Any]:
        with use_session(who):
            first = Host(engine, store, checkpoints, "write", clock)
            task_id = await _interrupted_run(first)
            item_id = f"workitem:orchestrator:{task_id}"
            store.revoke(engine.work_items.rows[item_id]["metadata"]["delegation_id"])
            second = Host(engine, store, checkpoints, None, clock)
            consumer = _consumer(second, engine, clock, who)
            clock.now = START + RUN_HOLD_SECONDS + 1
            outcomes = await consumer.run_once()
            again = await consumer.run_once()
            stream = await A2AEventStreams(
                second.log, second.authority
            ).resume_from_cursor(task_id, 0)
            assert stream is not None
            events = await stream.batch()
            task = await _projected(second, task_id)
            return {
                "outcomes": outcomes,
                "again": again,
                "effects": second.executor.effects,
                "events": events,
                "finished": stream.finished,
                "state": task,
                "cancels": engine.work_items.cancels,
                "now_ms": int(clock.now * 1000),
            }

    out = asyncio.run(scenario())

    assert [o.outcome for o in out["outcomes"]] == ["failed"]
    assert out["again"] == []  # the item is terminal: nothing is reclaimed twice
    assert out["effects"] == []  # no step ran under the revoked delegation
    final = out["events"][-1]
    assert final["state"] == "failed" and final["final"] is True
    assert [e["state"] for e in out["events"]] == ["working", "failed"]
    assert out["finished"] is True and out["state"] == "failed"
    # CancelWorkItem finished the item on the injected clock.
    [cancel] = out["cancels"]
    assert cancel["now_ms"] == out["now_ms"]


def _reclaim_after_expiry(
    monkeypatch: pytest.MonkeyPatch,
    tamper: Any,
    *,
    reader: Any = "store",
    scopes: frozenset[str] = frozenset({"kg:read", "kg:write"}),
) -> dict[str, Any]:
    """Interrupt a run, let ``tamper(engine, store, item_id)`` change its delegation, reclaim."""
    engine, store, checkpoints, clock = _world(monkeypatch)
    who = session(scopes)

    async def scenario() -> dict[str, Any]:
        with use_session(who):
            first = Host(engine, store, checkpoints, "write", clock)
            task_id = await _interrupted_run(first)
            item_id = f"workitem:orchestrator:{task_id}"
            tamper(engine, store, item_id)
            second = Host(engine, store, checkpoints, None, clock, reader)
            consumer = _consumer(second, engine, clock, who)
            clock.now = START + RUN_HOLD_SECONDS + 1
            outcomes = await consumer.run_once()
            stream = await A2AEventStreams(
                second.log, second.authority
            ).resume_from_cursor(task_id, 0)
            assert stream is not None
            events = await stream.batch()
            return {
                "outcomes": [o.outcome for o in outcomes],
                "effects": second.executor.effects,
                "requests": second.executor.requests,
                "sessions": second.executor.sessions,
                "states": [e["state"] for e in events if e["kind"] == "status-update"],
                "status": engine.work_items.rows[item_id]["status"],
            }

    return asyncio.run(scenario())


@pytest.mark.spec("ARBORA-A2A-R001.2", "ARBORA-A2A-R001.2.2")
def test_reclaim_resumes_under_the_delegation_of_the_run_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _reclaim_after_expiry(monkeypatch, lambda *_: None)

    assert out["outcomes"] == ["resumed"]
    assert out["effects"] == ["notify"]
    # The resumed run's tools are bounded by the delegation's operations.
    [request] = out["requests"]
    assert set(request.allowed_tools or ()) <= {"agent:helper"}


@pytest.mark.spec("ARBORA-A2A-R001.2", "ARBORA-A2A-R001.2.2")
def test_reclaim_refuses_a_delegation_of_another_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def foreign(engine: Any, store: DelegationStore, item_id: str) -> None:
        store.reassign(
            engine.work_items.rows[item_id]["metadata"]["delegation_id"], "person:two"
        )

    out = _reclaim_after_expiry(monkeypatch, foreign)

    assert out["outcomes"] == ["failed"]
    assert (
        out["effects"] == []
    )  # no step ran under a delegation the owner does not hold
    assert out["states"] == ["working", "failed"]
    assert out["status"] == "cancelled"


@pytest.mark.spec("ARBORA-A2A-R001.2", "ARBORA-A2A-R001.2.2")
def test_reclaim_refuses_a_claim_that_names_no_delegation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def anonymous_claim(engine: Any, store: DelegationStore, item_id: str) -> None:
        claim = engine.work_items.claim

        def without(request: dict[str, Any]) -> dict[str, Any]:
            return {**claim(request), "delegation_id": None}

        engine.work_items.claim = without

    out = _reclaim_after_expiry(monkeypatch, anonymous_claim)

    assert out["outcomes"] == ["failed"]
    assert out["effects"] == []
    assert out["status"] == "cancelled"


@pytest.mark.spec("ARBORA-A2A-R001.2", "ARBORA-A2A-R001.2.2")
def test_reclaim_refuses_when_the_host_cannot_read_delegations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _reclaim_after_expiry(monkeypatch, lambda *_: None, reader=None)

    assert out["outcomes"] == ["failed"]
    assert out["effects"] == []


@pytest.mark.spec("ARBORA-A2A-R001.2.2.1")
def test_a_run_that_is_taken_up_again_works_as_its_owner_and_never_as_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept: list[Any] = []

    def delegated(engine: Any, store: DelegationStore, item_id: str) -> None:
        name = engine.work_items.rows[item_id]["metadata"]["delegation_id"]
        kept.append(store.records[name])

    out = _reclaim_after_expiry(
        monkeypatch, delegated, scopes=frozenset({"kg:read", "kg:write", "kg:admin"})
    )

    assert out["outcomes"] == ["resumed"]
    [own], [record] = out["sessions"], kept
    assert own.actor.actor_id == record["principal"]
    # The host holds more than the run was given.
    assert own.scopes == set(record["operations"]) == {"kg:read", "kg:write"}
    assert own.actor.credential_lease.state == "revoked"
