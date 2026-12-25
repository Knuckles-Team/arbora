"""What became of a confirmed call: the plan lease with its journal row (ARBORA-OPS-R901.1)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.api.invoke.audit import EffectRow
from arbora.api.invoke.plan import PlanState
from arbora.api.invoke.plan_outcome import plan_outcome
from arbora.api.registry import AuditClass, Confirm, Effect
from arbora.security.operation_result import OpError, OpResult
from tests.api.test_invoke_contract import operation, run, setup_services


class Killed(BaseException):
    """The process ends here; nothing after it runs."""


def _planned(**fields: Any) -> tuple[Any, ...]:
    services, runtime, audit, journal, leases = setup_services(
        operation(confirm=Confirm.PLAN, **fields)
    )
    preview = run(services, idempotency_key=None)
    assert preview.code == "CONFIRMATION_REQUIRED", preview
    return services, runtime, journal, leases, preview.details["plan_ref"]


def _shown(journal: Any, leases: Any, plan: str, now_ms: int) -> PlanState:
    (key,) = journal.rows
    return plan_outcome(leases.rows[plan], asyncio.run(journal.look(key)), now_ms)


def _kill_at(moment: str, runtime: Any, leases: Any) -> None:
    """End the process before the lease is spent, after it, or while the call runs."""
    spend, dispatch = leases.transition, runtime.dispatch
    alive = [False]

    async def transition(**fields: Any) -> Any:
        if moment == "before the lease is spent" and not alive[0]:
            raise Killed
        answer = await spend(**fields)
        if moment == "after the lease is spent" and not alive[0]:
            raise Killed
        return answer

    async def dispatched(*args: Any) -> Any:
        answer = await dispatch(*args)
        if moment == "while the call runs" and not alive[0]:
            raise Killed
        return answer

    leases.transition, runtime.dispatch = transition, dispatched
    runtime.revive = lambda: alive.__setitem__(0, True)


@pytest.mark.spec("ARBORA-OPS-R901.1")
@pytest.mark.parametrize(
    "moment",
    ["before the lease is spent", "after the lease is spent", "while the call runs"],
)
def test_a_kill_shows_an_unknown_outcome_and_the_call_never_runs_twice(
    moment: str,
) -> None:
    services, runtime, journal, leases, plan = _planned()
    _kill_at(moment, runtime, leases)
    with pytest.raises(Killed):
        run(services, plan_ref=plan)
    before = len(runtime.calls)
    runtime.revive()
    assert _shown(journal, leases, plan, now_ms=1) is PlanState.EXECUTING
    assert _shown(journal, leases, plan, now_ms=400_000) is PlanState.UNKNOWN
    assert run(services, plan_ref=plan).code == "INDETERMINATE"
    assert len(runtime.calls) == before


@pytest.mark.spec("ARBORA-OPS-R901.1")
def test_a_confirmed_read_is_in_the_journal_as_well() -> None:
    services, runtime, journal, _, plan = _planned(effect=Effect.READ)
    assert run(services, plan_ref=plan).code == "OK"
    assert run(services, plan_ref=plan).code == "OK"  # what it answered
    assert len(runtime.calls) == 1 == len(journal.completions)


ACTIVE = {"status": "active", "hard_expires_at_ms": 100}
USED = {**ACTIVE, "status": "consumed"}


@pytest.mark.spec("ARBORA-OPS-R901.1")
@pytest.mark.parametrize(
    ("lease", "row", "now", "state"),
    [
        (ACTIVE, None, 99, PlanState.ISSUED),
        (ACTIVE, None, 100, PlanState.EXPIRED),
        (USED, None, 99, PlanState.UNKNOWN),  # used, and nobody wrote what for
        (ACTIVE, EffectRow(50), 99, PlanState.EXECUTING),
        (USED, EffectRow(50), 99, PlanState.EXECUTING),
        (USED, EffectRow(0), 380_001, PlanState.UNKNOWN),
        (ACTIVE, EffectRow(0), 380_001, PlanState.UNKNOWN),  # never "expired unused"
        (USED, EffectRow(0, OpResult({})), 380_001, PlanState.DONE),
        (USED, EffectRow(50, OpError("INTERNAL")), 99, PlanState.FAILED),
    ],
)
def test_the_state_comes_from_the_lease_and_the_row(
    lease: Any, row: EffectRow | None, now: int, state: PlanState
) -> None:
    assert plan_outcome(lease, row, now) is state


@pytest.mark.spec("ARBORA-OPS-R901.1")
def test_an_operation_that_asks_for_a_confirmation_has_an_audit_class() -> None:
    with pytest.raises(ValueError, match="confirmed operation requires an audit"):
        operation(effect=Effect.READ, confirm=Confirm.PLAN, audit=AuditClass.NONE)
