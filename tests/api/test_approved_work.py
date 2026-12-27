"""A call that a person approved is carried out for the starter (ARBORA-A2A-R001.2.2.6)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.run_delegation import passed_on
from arbora.a2a.run_session import working_session
from arbora.access.approval_decision import Approved
from arbora.api.invoke.approved_work import carried_out
from arbora.api.invoke.inner_calls import NestedCall
from arbora.api.invoke.pipeline import invoke
from arbora.api.mcp.caller import caller_from_session
from arbora.api.registry import Effect, Registry, Surface
from arbora.core.bypass_answers import call_answers
from arbora.security.person_reading import PresentRights
from arbora.security.run_rights import for_the_starter
from arbora.security.session import (
    GraphSession,
    SessionExpiredError,
    SessionRequiredError,
    current_session,
    resolve_session,
    use_session,
)
from tests.a2a.test_operation_bridge import session
from tests.api.test_invoke_contract import operation
from tests.api.test_run_requests import OP, _Host

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-A2A-R001.2.2.6")]
HELD = frozenset({"memory:write", "kg:write", "loops:control"})
RECORDED = frozenset({"memory:write", "kg:write"})


async def _still_all(_person: str) -> frozenset[str]:
    return HELD


@pytest.fixture
def run() -> Iterator[GraphSession]:
    """The session of a run that somebody with more rights than a run started."""
    whole = session(HELD)
    actor = replace(
        whole.actor,
        person_id="person:one",
        roles=tuple(HELD),
        credential_lease=None,
        credential_expires_at=int(time.time()) + 60,
        present_rights=PresentRights(HELD, lambda: _still_all("")),
    )
    own: GraphSession = working_session(
        whole.with_actor(actor),
        run_id="item-1",
        ends_at=int(time.time()) + 600,
        rights_of=_still_all,
        delegation=SimpleNamespace(
            delegation_id="a2a-run:item-1", operations=tuple(RECORDED)
        ),
    )
    with use_session(own):
        yield own


def _write(**changes: Any) -> Any:
    fields = {"id": OP, "effect": Effect.WRITE, "scopes": frozenset({"memory:write"})}
    return operation(**{**fields, **changes})


class _Served(_Host):
    """The pipeline for a run, with the session that each dispatched call worked in."""

    def __init__(self, run: GraphSession, op: Any = None, **more: Any) -> None:
        super().__init__(op or _write(), **more)
        self.run = run
        self.worked_in: list[Any] = []
        self.inner: list[tuple[str, NestedCall]] = []
        self.answers: list[Any] = []
        dispatch = self.runtime.dispatch

        async def seen(op: Any, params: Any, context: Any) -> Any:
            bound = resolve_session()
            claims = dict(bound.engine_verified_context())
            assert frozenset(context.caller.engine_claims["scopes"]) == frozenset(
                claims["scopes"]
            )
            self.worked_in.append((bound, claims))
            await self.inside(context)
            return await dispatch(op, params, context)

        self.runtime.dispatch = seen

    async def inside(self, context: Any) -> None:
        """What the handler of the first call calls further."""
        calls, self.inner = self.inner, []
        for op_id, nested in calls:
            self.answers.append(
                await invoke(
                    op_id,
                    {"subject": "n"},
                    context.caller,
                    Surface.HTTP,
                    services=self.services,
                    nested=nested,
                )
            )

    async def ask(self, run: str = "item-1", name: str = "a", **options: Any) -> Any:
        who = caller_from_session(self.run, credential_kind="session")
        options.setdefault("require_plan", True)
        return await self.call(run, name, who=who, **options)

    async def approved(self) -> Any:
        """The call after the yes of a person."""
        held = await self.ask()
        plan_ref = held.details["plan_ref"]
        self.approve(plan_ref)
        return await self.ask(plan_ref=plan_ref)

    @property
    def claims(self) -> dict[str, Any]:
        [(_bound, claims)] = self.worked_in
        return claims


async def test_an_ordinary_call_of_a_run_stays_in_its_delegation(run: Any) -> None:
    host = _Served(run, verdict="allow")
    assert (await host.ask(require_plan=False)).code == "OK"
    assert host.claims["scopes"] == sorted(RECORDED)
    assert host.claims["delegation_id"] == "a2a-run:item-1"


async def test_after_the_yes_the_call_has_the_rights_of_the_starter_once(
    run: Any,
) -> None:
    host = _Served(run)
    with call_answers() as answers:
        assert (await host.approved()).code == "OK"
    assert host.claims["scopes"] == sorted(HELD)
    assert "delegation_id" not in host.claims
    # The one who said yes is on the record. The call is the starter's.
    assert answers.approved == ["person:ed"]
    assert host.claims["principal"] == "person:one"
    # The next call of the run is in the delegation again.
    host.worked_in.clear()
    host.verdict = "allow"
    assert (await host.ask(name="b", require_plan=False)).code == "OK"
    assert host.claims["scopes"] == sorted(RECORDED)
    assert current_session() is run


async def test_a_question_ends_with_the_time_of_its_run(run: Any) -> None:
    """The rule gives more time than the run has; the yes in this time still counts."""
    host = _Served(run)
    held = await host.ask()
    lease = host.services.plans._leases.rows[held.details["plan_ref"]]
    assert 0 < lease["grant"]["gate_expires_in_ms"] <= 600_000
    host.approve(held.details["plan_ref"])
    assert (await host.ask(plan_ref=held.details["plan_ref"])).code == "OK"


async def test_what_the_call_starts_or_leaves_behind_inherits_nothing(run: Any) -> None:
    host = _Served(run)
    assert (await host.approved()).code == "OK"
    [(outside, _claims)] = host.worked_in
    assert passed_on(outside).scopes == RECORDED
    with pytest.raises(SessionExpiredError):
        outside.ensure_authority_current()
    run.ensure_authority_current()


async def test_the_code_of_a_run_can_not_leave_its_delegation(run: Any) -> None:
    wider = replace(run, run_delegation="", run_operations=frozenset())
    with pytest.raises(SessionRequiredError):
        resolve_session(wider)
    with pytest.raises(SessionRequiredError):
        resolve_session(replace(run, run_operations=HELD))


@pytest.mark.parametrize("kind", ["bypass", "payment"])
async def test_without_the_yes_of_a_person_for_a_change_it_stays_inside(
    run: Any, kind: str
) -> None:
    host = _Served(run, _write(pays=kind == "payment"))
    if kind == "bypass":

        class _Arbora:
            async def verify(self, _lease: Any, **_facts: Any) -> Approved:
                return Approved("person:ed", "Ed", "person:ed", 1, False, "bypass")

        host.services.plans._authority = _Arbora()
    with call_answers() as answers:
        answer = await host.approved()
    assert answer.code == "OK", answer
    assert host.claims["scopes"] == sorted(RECORDED)
    assert answers.approved == []


async def test_a_read_with_a_used_plan_stays_inside(run: Any) -> None:
    who = SimpleNamespace(session=run)
    call = SimpleNamespace(plan_ref="p", op=_write(effect=Effect.READ), caller=who)
    async with carried_out(call) as sent:
        assert sent is call


async def test_a_change_that_no_run_may_do_alone_asks_also_when_the_engine_allows_it(
    run: Any,
) -> None:
    op = _write(scopes=frozenset({"loops:control"}))
    host = _Served(run, op, verdict="allow")
    assert (await host.ask()).code == "CONFIRMATION_REQUIRED"
    assert not host.worked_in
    assert (await host.approved()).code == "OK"
    assert "loops:control" in host.claims["scopes"]


async def test_a_read_that_no_run_may_do_is_refused_and_asks_nobody(run: Any) -> None:
    op = _write(effect=Effect.READ, scopes=frozenset({"loops:control"}))
    answer = await _Served(run, op, verdict="allow").ask()
    assert answer.code == "SCOPE_REQUIRED"
    assert answer.details["missing_scopes"] == ["loops:control"]
    assert answer.details["reason"] == "not_carried_by_a_run"


async def test_a_call_inside_the_approved_one_is_in_the_delegation_again(
    run: Any,
) -> None:
    """The yes names one call. What its handler calls further was shown to nobody."""
    host = _Served(run)
    allowed = _write(id="graph.read", effect=Effect.READ)
    refused = _write(
        id="graph.audit", effect=Effect.READ, scopes=frozenset({"loops:control"})
    )
    served = Registry([_write(), allowed, refused])
    host.services = replace(host.services, registry=served)
    host.inner = [("graph.read", NestedCall()), ("graph.audit", NestedCall())]
    assert (await host.approved()).code == "OK"
    [(outside, wide), (inside, narrow)] = host.worked_in
    assert (wide["scopes"], narrow["scopes"]) == (sorted(HELD), sorted(RECORDED))
    assert inside is run and outside is not run
    [read, audit] = host.answers
    assert (read.code, audit.code) == ("OK", "SCOPE_REQUIRED")
    assert audit.details["reason"] == "not_carried_by_a_run"


async def test_a_yes_that_nobody_can_read_again_sends_nothing_and_says_so(
    run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _Served(run)

    async def silent(*_plan: Any) -> Any:
        raise RuntimeError("no answer")

    monkeypatch.setattr(type(host.services.plans), "approval_of", silent)
    answer = await host.approved()
    assert (answer.code, host.worked_in) == ("UNAVAILABLE", [])
    assert "ask again" in answer.details["reason"]


_CHILD = {"conversation_target": "c", "content": "go on", "idempotency_key": "k"}
STARTS: dict[str, dict[str, Any]] = {
    "dispatch": {"message": None, "decision": None, "idempotency_key": "k"},
    "admit_child_message": {**_CHILD, "expected_revision": 1},
    "admit_continuation": {**_CHILD, "history_revision": 1},
}


@pytest.mark.parametrize("start", STARTS)
async def test_a_run_that_the_call_starts_belongs_to_the_run_around_it(
    run: Any, start: str
) -> None:
    """The started run goes on after the call, whose own session ends with it."""
    going_on: list[asyncio.Task[Any]] = []

    async def later() -> Any:
        await asyncio.sleep(0.01)
        return resolve_session()

    class _Admitted(Exception):
        pass

    def admitted(_scope: str) -> Any:
        going_on.append(asyncio.create_task(later()))
        raise _Admitted

    door = MagicMock(_session=admitted)
    with for_the_starter(run) as outside:
        with pytest.raises(_Admitted):
            await getattr(WorkItemA2AAuthority, start)(door, **STARTS[start])
        assert resolve_session() is outside
    assert await going_on[0] is run
