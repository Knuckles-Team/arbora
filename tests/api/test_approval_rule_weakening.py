"""A weakening of a rule is approved under the rule it replaces (ARBORA-OPS-R992.1)."""

from __future__ import annotations

import pytest

from tests.api import test_governance_writes_by_process as base

pytestmark = pytest.mark.spec("ARBORA-OPS-R992.1")


@pytest.mark.asyncio
async def test_a_weakening_needs_the_old_rules_approval() -> None:
    services = base._services(two_person=True)
    gate = await base._plan("approvals.rules.set", {**base.SET, "quorum": 1}, services)
    assert gate.subject == "restart.service"
    assert gate.two_person is True and gate.approver_roles == ("ops",)
    removal = await base._plan(
        "approvals.rules.remove", {"action_kind": "restart.service"}, services
    )
    assert removal.subject == "restart.service" and removal.two_person is True


@pytest.mark.asyncio
async def test_a_rule_change_after_preview_makes_the_confirm_stale() -> None:
    from arbora.api.invoke.pipeline_authority import _subject_changed
    from arbora.api.invoke.plan import PlanBinding

    binding = PlanBinding(
        "approvals.rules.set", "d", "human:ann", "t1", "r", "g", "write", "plan"
    )

    async def validate(plan_ref: str, bound: object) -> object:
        return {"grant": {}}, None

    params = {**base.SET, "quorum": 1}
    tightened = base._services(two_person=True)
    tightened.plans.validate = validate
    stale = await _subject_changed(
        base._op("approvals.rules.set"), binding, params, "p", tightened
    )
    assert stale is not None and stale.code == "PLAN_STALE"


@pytest.mark.asyncio
async def test_a_strengthening_needs_only_the_operator() -> None:
    services = base._services(two_person=False)
    gate = await base._plan("approvals.rules.set", {**base.SET, "quorum": 2}, services)
    assert gate.subject == ""
