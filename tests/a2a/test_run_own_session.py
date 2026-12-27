"""A run works under its delegation from its start, not under a token (ARBORA-A2A-R001.2.2.1)."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs
from arbora.a2a import run_delegation, run_lifecycle
from arbora.a2a.run_worker import RunWorkerRefused
from arbora.core.settings import RuntimeConfig
from arbora.security.people import directory_people
from arbora.security.person_reading import PresentRights, require_present_rights
from arbora.security.session import (
    SessionExpiredError,
    current_session,
    resolve_session,
    use_session,
)
from arbora.work_items import heartbeat
from tests.a2a.test_operation_bridge import session
from tests.a2a.test_person_runs import (
    ACTIVE,
    ITEM,
    TASK,
    Door,
    Events,
    authority_of,
)
from tests.a2a.test_run_worker import Engine, claimed, worker

pytestmark = pytest.mark.spec("ARBORA-A2A-R001.2.2.1")
#: The life of an access token in these tests, in seconds.
TOKEN_S = 2
RIGHTS = frozenset({"kg:read", "work:write", "work:submit"})


async def _signed_out() -> frozenset[str]:
    raise PermissionError("the sign-in has ended")


def signed_in(seconds: float = TOKEN_S, rights: Any = _signed_out) -> Any:
    """The session of a person with a token of ``seconds`` that signs out right after."""
    whole = session(RIGHTS)
    actor = replace(
        whole.actor,
        person_id="bea",
        roles=tuple(RIGHTS),
        credential_lease=None,
        credential_expires_at=int(time.time() + seconds),
        present_rights=PresentRights(RIGHTS, rights),
    )
    return whole.with_actor(actor)


class People:
    """The engine's directory: what ``bea`` may do now, whatever she signed in with."""

    def __init__(self) -> None:
        self.held = RIGHTS

    async def rights(self, principal: str) -> frozenset[str]:
        assert principal == "bea"
        return self.held

    async def sessions_ended(self, _principal: str, _started: int) -> bool:
        return False


class SlowAgent:
    """An agent whose model answers after the token has ended; then it calls a tool."""

    async def also(self) -> None:
        """What a test asks in addition, inside the run."""

    def __init__(self, before_the_call: Any = lambda: None) -> None:
        self.calls, self.before, self.session = 0, before_the_call, None

    async def execute_agent(self, request: Any, *, session: Any) -> Any:
        self.session = session
        await asyncio.sleep(TOKEN_S + 0.5)
        self.before()
        await self.also()
        await agent_runs.require_run_effect()
        # What an operation asks before it reaches the engine.
        await require_present_rights(resolve_session(required_scope="kg:read"))
        assert current_session() == session
        assert session.engine_verified_context()["principal"] == "person:one"
        self.calls += 1
        return SimpleNamespace(run_id=request.run_id, output="hello", usage=None)


async def _run(agent: Any, door: Door, state: Any = lambda: ACTIVE) -> Any:
    """One run that a person with a short token starts; its events and the directory."""
    config, people, events = RuntimeConfig(), People(), Events()
    directory_people(config).bind(people)  # type: ignore[arg-type]
    agent.people = people
    authority = authority_of(door, agent, state, events, config)
    caller = signed_in()
    with use_session(caller):
        await authority.runs._run(
            door,
            item_id=ITEM,
            session=caller,
            agent_name="helper",
            task="hello",
            task_id=TASK,
            context_id="c",
            run_id=TASK,
        )
    return events


async def test_a_run_outlives_the_token_and_the_sign_in_that_started_it() -> None:
    door, agent = Door(), SlowAgent()
    events = await _run(agent, door)
    assert (agent.calls, door.log) == (1, ["claim", "commit:succeeded"])
    assert [state for state, *_ in events.seen] == ["working", None, "completed"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"principal_active": False}, "PERSON_DISABLED"),
        ({"holds_tool_scope": False}, "RIGHT_LOST"),
        ({"standing": "revoked"}, "DELEGATION_REVOKED"),
        ({"standing": "expired"}, "DELEGATION_ENDED"),
    ],
)
async def test_after_the_token_the_next_call_is_still_judged_and_the_end_is_stored(
    change: dict[str, Any], reason: str
) -> None:
    now = [ACTIVE]
    door = Door()
    agent = SlowAgent(lambda: now.__setitem__(0, {**ACTIVE, **change}))
    events = await _run(agent, door, lambda: now[0])
    assert (agent.calls, door.log) == (0, ["claim", "commit:failed"])
    assert events.seen[-1][:2] == ("failed", reason)


async def test_a_right_taken_away_during_the_run_refuses_the_next_call() -> None:
    door = Door()
    agent: Any = SlowAgent(lambda: setattr(agent.people, "held", frozenset()))
    events = await _run(agent, door)
    assert (agent.calls, door.log[-1]) == (0, "commit:failed")
    assert events.seen[-1][:2] == ("failed", "RIGHT_LOST")


async def test_a_person_who_can_not_be_read_for_a_moment_loses_no_run() -> None:
    async def silent(_principal: str) -> frozenset[str]:
        raise ConnectionError

    async def ask_the_run() -> None:
        agent.people.rights = silent
        await agent_runs.require_run_effect()
        agent.asked = True
        del agent.people.rights

    door = Door()
    agent: Any = SlowAgent()
    agent.also = ask_the_run
    await _run(agent, door)
    assert (agent.asked, door.log[-1]) == (True, "commit:succeeded")


async def test_nothing_of_the_run_keeps_its_session_after_the_end() -> None:
    agent = SlowAgent()
    await _run(agent, Door())
    with pytest.raises(SessionExpiredError):
        agent.session.ensure_authority_current()  # type: ignore[attr-defined]


@pytest.mark.parametrize("lost", ["commit", "event"])
async def test_the_end_is_stored_although_a_last_write_fails(
    lost: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_lifecycle, "_WRITE_AGAIN_S", (0.0, 0.0), raising=False)
    door, commit, failures = Door(), Door._commit, [ConnectionError(), TimeoutError()]

    def flaky(**fields: Any) -> Any:
        if failures:
            raise failures.pop()
        return commit(door, **fields)

    async def refuse(_self: Any, _item: str, draft: Any, **_k: Any) -> int:
        if draft.get("final"):
            raise ConnectionError
        return 1

    if lost == "commit":
        monkeypatch.setattr(door, "_commit", flaky)
    else:
        monkeypatch.setattr(Events, "publish", refuse)
    await _run(SlowAgent(), door)
    # An answer that nobody can read is no success.
    ended = {"commit": "succeeded", "event": "failed"}[lost]
    assert (door.log[-1], door.row["status"]) == (f"commit:{ended}", ended)


@pytest.mark.parametrize("taken_as", ["the same request", "another request"])
async def test_an_end_whose_answer_was_lost_is_stored_once(
    taken_as: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine keeps its answer under the key of a write, and compares the request."""
    monkeypatch.setattr(run_lifecycle, "_WRITE_AGAIN_S", (0.0, 0.0))
    door, asked = Door(), []
    commit = door._commit

    def answer_lost(**fields: Any) -> Any:
        time.sleep(0.002)  # the time of the request is in milliseconds
        asked.append(fields)
        if len(asked) == 1:
            commit(**fields)
            raise ConnectionError("the answer was lost")
        first = {**asked[0], "seen": taken_as}
        if {**fields, "seen": "the same request"} != first:
            raise ValueError("IDEMPOTENCY_CONFLICT")
        return {"outcome": "committed"}

    monkeypatch.setattr(door, "_commit", answer_lost)
    events = await _run(SlowAgent(), door)
    said = [state for state, _reason, _text in events.seen]
    assert (door.row["status"], said[-1]) == ("succeeded", "completed"), said


@pytest.mark.parametrize(
    ("reason", "waits"), [("DELEGATION_ENDED", True), ("PERSON_DISABLED", False)]
)
def test_a_run_that_waits_when_its_time_ends_goes_on_waiting(
    reason: str, waits: bool
) -> None:
    now: list[str | None] = [None]
    at = worker(Engine(), standing=lambda: now[0])
    with use_session(session(RIGHTS)):
        claim = claimed(at)
        now[0] = reason
        if waits:
            assert heartbeat(at, ITEM, claim, lease_ttl_s=30)
        with pytest.raises(RunWorkerRefused) as refused:
            at.require_effect()
    assert refused.value.reason == reason


def _started(outer: Any) -> Any:
    from arbora.a2a.run_session import run_ends_at, working_session

    ends_at = run_ends_at(outer, now=time.time(), seconds=600)
    return working_session(
        outer, run_id="r", ends_at=ends_at, rights_of=People().rights
    )


def test_a_run_that_a_run_starts_ends_no_later_than_the_outer_one() -> None:
    outer = _started(signed_in())
    inner = _started(outer)
    leases = [each.actor.credential_lease for each in (outer, inner)]
    assert leases[0] is not leases[1]
    assert leases[1].run_deadline <= leases[0].run_deadline
    # The outer run ends; what it started goes on.
    leases[0].revoke("run_ended")
    inner.ensure_authority_current()


def test_a_session_that_rests_on_no_token_is_kept() -> None:
    whole = session(RIGHTS)  # its lease is renewed by whoever holds it
    own = _started(whole)
    assert own.actor.credential_lease is whole.actor.credential_lease
    # It is the session of a run now, and no longer that of the request (R918.80).
    assert (whole.actor.used_by, own.actor.used_by) == ("request", "run")


@pytest.mark.parametrize(
    ("bounds", "seconds"),
    [({}, 4 * 3600), ({"open_seconds": 90}, 90), ({"open_seconds": 9e9}, 86_340)],
)
def test_the_time_of_a_run_is_the_bound_of_the_operator(
    bounds: dict[str, Any], seconds: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.a2a.run_session import run_seconds

    monkeypatch.setenv("ARBORA_RUN_BOUNDS", json.dumps(bounds))
    assert run_seconds(RuntimeConfig()) == seconds


@pytest.mark.spec("ARBORA-A2A-R001.2.2.5")
@pytest.mark.asyncio
@pytest.mark.parametrize(("run_id", "asked"), [("run-1", "run-1"), (None, "item-1")])
async def test_a_run_finds_its_delegation_under_its_own_name(
    monkeypatch: pytest.MonkeyPatch, run_id: str | None, asked: str
) -> None:
    """The engine may name the task after its item; the admission wrote the run's name."""
    found: list[str] = []

    async def delegation(_read: Any, _session: Any, name: str) -> None:
        found.append(name)

    given: dict[str, Any] = {}
    monkeypatch.setattr(run_delegation, "delegation_of_work", delegation)
    monkeypatch.setattr(run_lifecycle, "run_ends_at", lambda *_args, **_times: 1)
    monkeypatch.setattr(
        run_lifecycle, "working_session", lambda _session, **names: given.update(names)
    )
    host = SimpleNamespace(
        seconds=1,
        _get_clock=lambda: lambda: 0,
        _get_standing_reader=lambda: None,
        _people=SimpleNamespace(rights=None),
    )
    await run_lifecycle.RunLifecycle._own_or_end(
        host,  # type: ignore[arg-type]
        None,
        "item-1",
        None,
        run_id,
        task_id="item-1",
        context_id="",
    )
    assert found == [asked]
    assert given["run_id"] == asked
