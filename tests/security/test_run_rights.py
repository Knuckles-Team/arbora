"""No session that a run works in decides an approval, however its person signed in.

ARBORA-IDENTITY-R004.1. The runs themselves are in ``tests/api/test_task_plans.py``,
``tests/api/test_process_ops.py``, ``tests/a2a/test_run_rights_served.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.mcp.caller import caller_from_session
from arbora.api.ops import plan_fleet_steps
from arbora.security.run_rights import without_approvals
from arbora.security.scope_registry import approver_groups, scope_classes
from arbora.security.session import current_session, use_session
from arbora.workflow_worker import WorkflowRunStarter, WorkflowWorker
from tests.security._signed_in import DECIDING, approver

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R004.1")


def test_every_name_that_stands_for_a_decision_goes_and_nothing_else() -> None:
    person = approver()
    scopes = {name for name, kind in scope_classes().items() if kind == "approver"}
    # Each of these decides what somebody else proposed.
    others = {"catalog:access-decide", "knowledge:approve", "skills:review"}
    assert scopes and others <= person.scopes
    scopes |= others
    assert scopes | set(approver_groups().values()) == DECIDING
    run = without_approvals(person)
    assert person.scopes - run.scopes == scopes
    assert run.actor.roles == ("kg:read", "operator")
    assert run.actor.groups == ("staff",)
    # Who asks, in which tenant, through what and until when stays as it was.
    assert (run.actor.actor_id, run.tenant) == (person.actor.actor_id, person.tenant)
    assert run.actor.credential_lease is person.actor.credential_lease


def test_a_session_that_decides_nothing_stays_the_same_object() -> None:
    run = without_approvals(approver())
    assert without_approvals(run) is run
    assert without_approvals(None) is None


def test_the_step_of_a_plan_calls_without_the_right_to_decide() -> None:
    person = caller_from_session(
        approver(), credential_kind="oidc", request_id="r", mfa_at_ms=7
    )
    step = plan_fleet_steps._step_caller(person)
    assert not DECIDING & (step.effective_scopes | step.session.scopes)
    kept = ("principal", "credential_kind", "request_id", "mfa_at_ms")
    assert [getattr(step, n) for n in kept] == [getattr(person, n) for n in kept]


async def test_a_workflow_run_works_without_the_right_to_decide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def run(_self: Any, _item: str) -> str:
        seen.append(current_session())
        return "done"

    monkeypatch.setattr(WorkflowWorker, "run", run)
    starter = WorkflowRunStarter(object, SimpleNamespace(), worker_ref="w")  # type: ignore[arg-type]
    person = approver()
    with use_session(person):
        await starter._run("item", person)
    assert seen == [without_approvals(person)]
    assert not DECIDING & seen[0].scopes
