"""A person's run: arbora works on it as the engine's record of its submitter allows."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs
from arbora.a2a import run_attempt, run_lifecycle
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.event_log import FAILURE_KEY
from arbora.a2a.run_delegation import (
    RunDelegationRefused,
    delegation_reason,
    run_delegation_id,
    run_standing,
)
from arbora.a2a.run_reclaim import A2ARunReclaimConsumer, ReclaimCandidate
from arbora.a2a.run_worker import RunWorker, RunWorkerRefused, held_claim
from arbora.api.invoke.raised_refusals import OperationRefused
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.people import directory_people
from arbora.security.session import use_session
from arbora.work_items import claim_specific
from tests._no_agent_stop import no_agent_stop
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
CONFIG = RuntimeConfig()
#: The basic role: what everybody holds who may sign in, and no right to shared data.
CALLER = session(frozenset({"kg:read", "work:write", "work:submit"}))
TENANT = str(CALLER.tenant)
TASK = "a2a-" + "1" * 64
ITEM = f"workitem:orchestrator:{TASK}"
ACTIVE = {
    "record": {
        "principal": "bea",
        "tenant": TENANT,
        "run_id": TASK,
        "kind": "agent_run",
        "revoked_at": None,
    },
    "standing": "active",
    "principal_active": True,
    "holds_tool_scope": True,
}


#: When the engine accepted the run.
ACCEPTED = 1_000


class Mismatch(Exception):
    code = "WORK_ITEM_SUBMITTER_MISMATCH"


class Door:
    """The engine's item behind both identities; it records who wrote what."""

    def __init__(self, submitter: Any = "bea") -> None:
        self.submitter = submitter and {"principal": submitter, "tenant": TENANT}
        self.row: dict[str, Any] = {
            "work_item_id": ITEM,
            "status": "ready",
            "submitter": self.submitter,
            "metadata": {"a2a_owner_ref": "a", "a2a_agent_definition": "d"},
        }
        self.held = False
        self.log: list[str] = []
        self.person = SimpleNamespace(
            get=self.get,
            cancel=self._cancel,
            cas_metadata=self._cas("person"),
            list_transitions=self.list_transitions,
        )

    _send = staticmethod(no_agent_stop)

    @property
    def work_items(self) -> Any:
        return self.person

    def list_transitions(self, *, limit: int, **_asked: Any) -> dict[str, Any]:
        assert limit == 1
        return {"entries": [{"state": "ready", "at_ms": ACCEPTED * 1000}]}

    def run_worker(self, standing: Any, submitter: str = "bea") -> RunWorker:
        assert submitter == "bea"
        door = SimpleNamespace(
            get=self.get,
            claim=self._claim,
            renew=self._renew,
            cas_metadata=self._cas("process"),
            commit_result=self._commit,
        )
        return RunWorker(
            door,
            graph="g",
            tenant=TENANT,
            submitter="bea",
            standing=lambda: standing("bea"),
        )

    def get(self, **_asked: Any) -> dict[str, Any]:
        return dict(self.row)

    def _claim(self, request: dict[str, Any]) -> dict[str, Any]:
        asked = {"principal": request["expected_submitter"], "tenant": TENANT}
        if asked != self.submitter:
            raise Mismatch
        if self.held:
            return {"claimed": False}
        self.row["status"] = "leased"
        self.log.append("claim")
        return {
            "claimed": True,
            "lease_holder_ref": request["worker_ref"],
            "lease_epoch": 1,
            "fencing_token": 1,
            "lease_expires_at_ms": request["now_ms"] + request["lease_ms"],
            "submitter": self.submitter,
        }

    def _cas(self, who: str) -> Any:
        def cas(**fields: Any) -> dict[str, Any]:
            self.row["metadata"] = fields["set_metadata"]
            self.log.append(f"{who} writes")
            return {"outcome": "applied"}

        return cas

    def _renew(self, **_fields: Any) -> dict[str, Any]:
        return {"renewed": True}

    def _cancel(self, **_fields: Any) -> dict[str, Any]:
        self.row["status"] = "cancelled"
        self.log.append("person cancels")
        return {"outcome": "cancelled"}

    def _commit(self, **fields: Any) -> dict[str, Any]:
        self.row["status"] = fields["outcome"]
        self.log.append(f"commit:{fields['outcome']}")
        return {"outcome": "committed"}


class Events:
    config = RuntimeConfig()

    def __init__(self) -> None:
        self.seen: list[tuple[str, Any, str]] = []

    async def publish(
        self, _item: str, draft: Any, *, claim: Any, metadata: Any = None
    ) -> int:
        parts = (draft.get("message") or {}).get("parts") or [{"text": ""}]
        reason = (metadata or {}).get(FAILURE_KEY)
        self.seen.append((draft.get("state"), reason, parts[0]["text"]))
        return len(self.seen)

    def show(self, _item: str, _frame: Any) -> None:
        """No stream follows these runs, so a live frame goes nowhere."""

    def notify(self, _item: str) -> None:
        return None


class Agent:
    """An agent whose run asks before each of two effects, as the host's ports do."""

    def __init__(self, between: Any = lambda: None, *, catches: bool = False) -> None:
        self.effects, self.between, self.catches = 0, between, catches

    async def execute_agent(self, request: Any, *, session: Any) -> Any:
        for _ in range(2):
            try:
                await agent_runs.require_run_effect()
                self.effects += 1
            except RunWorkerRefused:
                if not self.catches:
                    raise
            self.between()
        return SimpleNamespace(run_id=request.run_id, output="hello", usage=None)


def authority_of(
    door: Door, agent: Any, state: Any, events: Events, config: Any = CONFIG
) -> WorkItemA2AAuthority:
    """The task authority over ``door``; ``state`` answers the delegation record."""

    async def read(delegation_id: str) -> Any:
        assert delegation_id == run_delegation_id(TASK)
        answer = state()
        if isinstance(answer, Exception):
            raise answer
        return answer

    return WorkItemA2AAuthority(
        lambda: door,
        origins=RunOriginRegistry(),
        config=config,
        executor=agent,
        events=events,
        standing_reader=read,
    )


async def _run(
    door: Door, agent: Any, state: Any
) -> tuple[Events, dict[str, Any] | None]:
    """One run of ``bea``."""
    events = Events()
    return events, await work(authority_of(door, agent, state, events), door)


async def work(authority: WorkItemA2AAuthority, door: Door) -> dict[str, Any] | None:
    """Let ``authority`` run the one item of ``door``."""
    with use_session(CALLER):
        return await authority.runs._run(
            door,
            item_id=ITEM,
            session=CALLER,
            agent_name="helper",
            task="hello",
            task_id=TASK,
            context_id="c",
            run_id=TASK,
        )


async def test_a_run_whose_submitter_the_engine_names_starts_and_answers() -> None:
    door, agent = Door(), Agent()
    events, _ = await _run(door, agent, lambda: ACTIVE)
    assert agent.effects == 2
    assert door.log == ["claim", "commit:succeeded"]
    assert [state for state, *_ in events.seen] == ["working", None, "completed"]


@pytest.mark.parametrize("submitter", [None, "carl"])
async def test_a_run_of_nobody_or_of_somebody_else_ends_at_once_with_the_reason(
    submitter: Any,
) -> None:
    door, agent = Door(submitter), Agent()
    # The text of the record names the caller; it proves nothing.
    door.row["metadata"]["a2a_principal_ref"] = "bea"
    events, _ = await _run(door, agent, lambda: ACTIVE)
    assert agent.effects == 0
    assert door.log == ["person cancels"]
    [(state, reason, text)] = events.seen
    assert (state, reason) == ("failed", "RUN_NOT_FOUND")
    assert text.endswith("Nothing was done.")


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ({**ACTIVE, "principal_active": False}, "PERSON_DISABLED"),
        ({**ACTIVE, "holds_tool_scope": False}, "RIGHT_LOST"),
        ({**ACTIVE, "standing": "revoked"}, "DELEGATION_REVOKED"),
        ({**ACTIVE, "standing": "expired"}, "DELEGATION_ENDED"),
    ],
)
async def test_a_person_who_may_not_go_on_gets_no_run(state: Any, reason: str) -> None:
    door, agent = Door(), Agent()
    events, _ = await _run(door, agent, lambda: state)
    assert agent.effects == 0
    assert door.log == ["claim", "commit:failed"]
    [(last, said, text)] = events.seen
    assert (last, said) == ("failed", reason)
    assert text.endswith("Nothing was done.")


@pytest.mark.parametrize("state", [None, ConnectionError()], ids=["none", "no answer"])
async def test_a_run_without_a_readable_record_does_not_begin(state: Any) -> None:
    door, agent = Door(), Agent()
    events, _ = await _run(door, agent, lambda: state)
    assert (agent.effects, door.log[-1]) == (0, "person cancels")
    [(last, said, text)] = events.seen
    assert (last, said) == ("failed", "DELEGATION_INVALID")
    assert "was not started" in text


@pytest.mark.parametrize("catches", [False, True])
async def test_a_right_lost_between_two_effects_stops_the_second(catches: bool) -> None:
    now: list[Any] = [ACTIVE]

    def lose() -> None:
        now[0] = {**ACTIVE, "principal_active": False}

    door, agent = Door(), Agent(lose, catches=catches)
    events, _ = await _run(door, agent, lambda: now[0])
    assert agent.effects == 1
    assert door.log == ["claim", "commit:failed"]
    state, reason, text = events.seen[-1]
    assert (state, reason) == ("failed", "PERSON_DISABLED")
    assert text.endswith("What the run did before stays done.")


class People:
    """A directory whose administrator ends all sessions of ``bea`` at some time."""

    ended: Any = 0

    async def sessions_ended(self, principal: str, started: int) -> bool:
        assert principal == "bea"
        if isinstance(self.ended, Exception):
            raise self.ended
        return started <= self.ended


@pytest.mark.spec("ARBORA-IDENTITY-R055")
@pytest.mark.parametrize("catches", [False, True])
@pytest.mark.parametrize(
    ("ended", "said"),
    [
        (float("inf"), "SESSIONS_ENDED"),
        (PermissionError("no answer"), "STANDING_UNAVAILABLE"),
    ],
)
async def test_the_end_of_all_sessions_stops_the_next_effect_of_a_run(
    ended: Any, said: str, catches: bool
) -> None:
    config, people, events, door = RuntimeConfig(), People(), Events(), Door()
    directory_people(config).bind(people)  # type: ignore[arg-type]
    agent = Agent(lambda: setattr(people, "ended", ended), catches=catches)
    await work(authority_of(door, agent, lambda: ACTIVE, events, config), door)
    assert agent.effects == 1
    assert door.log == ["claim", "commit:failed"]
    state, reason, text = events.seen[-1]
    assert (state, reason) == ("failed", said)
    assert text.endswith("What the run did before stays done.")


@pytest.mark.spec("ARBORA-IDENTITY-R055")
@pytest.mark.parametrize("ended", [ACCEPTED - 1, ACCEPTED + 1])
@pytest.mark.parametrize("resumed", [False, True])
async def test_a_run_counts_from_its_acceptance_also_when_it_waits_or_is_resumed(
    ended: int, resumed: bool
) -> None:
    """Its worker comes long after the end of all sessions, on the first or a later host."""
    config, people, events, door = RuntimeConfig(), People(), Events(), Door()
    people.ended = ended
    directory_people(config).bind(people)  # type: ignore[arg-type]
    agent = Agent()
    authority = authority_of(door, agent, lambda: ACTIVE, events, config)
    if resumed:
        worker = await authority.runs.worker_of_item(door, door.get(), session=CALLER)
        with use_session(CALLER):
            claim = await asyncio.to_thread(
                claim_specific, worker, ITEM, token="t", lease_ttl_s=600
            )
            await authority.runs._run_claimed(
                door,
                held_claim(claim, worker),
                item_id=ITEM,
                session=CALLER,
                agent_name="helper",
                task="hello",
                task_id=TASK,
                context_id="c",
                run_id=TASK,
                resumed=True,
            )
    else:
        await work(authority, door)
    stopped = ended > ACCEPTED
    assert agent.effects == (0 if stopped else 2)
    assert door.log == ["claim", f"commit:{'failed' if stopped else 'succeeded'}"]
    assert events.seen[-1][1] == ("SESSIONS_ENDED" if stopped else None)


async def test_a_run_of_nobody_is_not_taken_up_again() -> None:
    door = Door(None)
    authority = authority_of(door, Agent(), lambda: ACTIVE, Events())
    with pytest.raises(RunDelegationRefused):
        await authority.runs.worker_of_item(door, door.get(), session=CALLER)


async def test_a_run_without_a_known_start_does_not_work() -> None:
    door, agent = Door(), Agent()
    door.person.list_transitions = lambda **_asked: None
    events, _ = await _run(door, agent, lambda: ACTIVE)
    assert (agent.effects, door.log) == (0, ["claim", "commit:failed"])
    assert events.seen[0][:2] == ("failed", "STANDING_UNAVAILABLE")


async def test_a_run_that_another_replica_holds_is_left_alone() -> None:
    door, agent = Door(), Agent()
    door.held = True
    events, _ = await _run(door, agent, lambda: ACTIVE)
    assert (agent.effects, door.log, events.seen) == (0, [], [])


async def test_a_claim_that_fails_ends_the_task_and_nobody_waits() -> None:
    door, agent = Door(), Agent()

    def down(request: dict[str, Any]) -> dict[str, Any]:
        raise ConnectionError

    door._claim = down  # type: ignore[method-assign]
    events, _ = await asyncio.wait_for(_run(door, agent, lambda: ACTIVE), 20)
    assert door.log == ["process writes", "person cancels"]
    assert door.row["metadata"][FAILURE_KEY] == "RUN_CLAIM_REFUSED"
    assert events.seen[0][:2] == ("failed", "RUN_CLAIM_REFUSED")


async def test_a_run_that_was_taken_over_writes_nothing_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    door = Door()

    async def attempt(_self: Any, worker: Any, *_a: Any, **_k: Any) -> Any:
        worker.lose()
        with pytest.raises(RunWorkerRefused) as refused:
            await worker.effect()
        return run_attempt._refused_attempt(refused.value.reason)

    monkeypatch.setattr(run_lifecycle.RunLifecycle, "_kept_attempt", attempt)
    events, _ = await _run(door, Agent(), lambda: ACTIVE)
    assert door.log == ["claim"]
    assert [state for state, *_ in events.seen] == ["working"]


@pytest.mark.parametrize(
    "record",
    [
        {"principal": "carl"},
        {"tenant": "other"},
        {"run_id": "other"},
        {"kind": "tool_task"},
    ],
)
def test_a_delegation_of_another_run_counts_as_none(record: dict[str, str]) -> None:
    state = {**ACTIVE, "record": {**ACTIVE["record"], **record}}  # type: ignore[dict-item]
    mine = {"tenant": TENANT, "run_id": TASK, "principal": "bea"}
    assert delegation_reason(state, **mine) == "DELEGATION_REVOKED"
    assert delegation_reason(ACTIVE, **mine) is None


@pytest.mark.parametrize(("lost", "reason"), [(1, None), (2, "STANDING_UNAVAILABLE")])
def test_one_lost_answer_about_the_person_is_asked_again(
    lost: int, reason: str | None
) -> None:
    waits: list[float] = []
    answers: list[Any] = [ConnectionError()] * lost + [ACTIVE]

    async def read(_delegation_id: str) -> Any:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    ask = run_standing(read, tenant=TENANT, run_id=TASK, sleep=waits.append)
    assert ask("bea") == reason
    assert len(waits) == 1


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({}, "SESSIONS_ENDED"),
        ({"standing": "revoked"}, "SESSIONS_ENDED"),
        ({"principal_active": False}, "PERSON_DISABLED"),
    ],
)
def test_the_end_of_the_sessions_is_named_and_not_what_follows_from_it(
    change: dict[str, Any], reason: str
) -> None:
    """The engine takes the delegation back with the sessions."""

    async def read(_delegation_id: str) -> Any:
        return {**ACTIVE, **change}

    async def ended(_principal: str) -> bool:
        return True

    ask = run_standing(read, tenant=TENANT, run_id=TASK, sessions_ended=ended)
    assert ask("bea") == reason


@pytest.mark.parametrize("known", ["SESSIONS_ENDED", None])
async def test_a_refused_claim_after_a_restart_names_what_arbora_knows(
    monkeypatch: pytest.MonkeyPatch, known: str | None
) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise OperationRefused("DELEGATION_INVALID", {})

    async def worker(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(refused=known)

    monkeypatch.setattr("arbora.work_items.claim_specific", refuse)
    consumer = A2ARunReclaimConsumer(
        authority=SimpleNamespace(runs=SimpleNamespace(worker_of_item=worker)),
        candidates=list,
        clock=lambda: 0.0,
        work_engine_provider=object,
    )
    with pytest.raises(RunDelegationRefused) as refused:
        await consumer._claim(object(), ITEM, ReclaimCandidate(CALLER, {}))
    assert refused.value.why == (known or "DELEGATION_INVALID")
