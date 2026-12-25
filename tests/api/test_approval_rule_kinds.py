"""The approval is asked for again when the connector call leaves, by the same rule.

A plan is gated by the rule of the called tool, by the one of ``fleet.call``, by the
built-in one, or by the rules of an outer operation and its inner call. The check at the
connector has to find the same rule, or a valid approval does not count there.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Mapping
from typing import Any

import pytest

from arbora.api.domain.fleet.approval_scope import VOUCHERS_BINDING
from arbora.api.registry import Effect
from arbora.mcp_server.approval_proofs import LateApprovals
from arbora.run_origin import agent_run
from tests.api.test_inner_calls import CALL, CREATE, RULE, TOOL, _Host

pytestmark = pytest.mark.spec("ARBORA-FLEET-R103.5")

ONE = {**RULE, "approver_roles": ["operator"]}
OTHERS = {**RULE, "approver_roles": ["others"]}
NONE = {"gate": "none"}
OUTER = "workflows.create"


class _Keeper:
    """Asks for the approval as a proof and a voucher do, when the call leaves."""

    def __init__(self) -> None:
        self.late = LateApprovals()
        self.said: list[Any] = []

    def covers(self, _tenant: str, _connector: str) -> bool:
        return True

    @contextlib.asynccontextmanager
    async def opened(self, plan: Any, *_call: Any, **_more: Any) -> AsyncIterator[str]:
        self.said.append(await self.late.approved(plan))
        yield plan.approval_id


def _host(rules: Mapping[str, Any], **options: Any) -> tuple[_Host, _Keeper]:
    keeper = _Keeper()
    options = {"effects": {"create": Effect.DESTRUCTIVE}, **options}
    host = _Host(rules, **options, **{VOUCHERS_BINDING: keeper})
    keeper.late.bind(host.services)
    forward = host.connector.call

    async def call(who: Any, server: str, tool: str, sent: Any, **facts: Any) -> Any:
        async with facts["approval_scope"](sent):
            return await forward(who, server, tool, sent, **facts)

    host.connector.call = call  # type: ignore[method-assign]
    return host, keeper


#: What gated the plan: the stored rules, and whether the built-in one is offered.
KINDS: dict[str, tuple[str, dict[str, Any], bool]] = {
    "the tool": ("fleet.call", {TOOL: ONE}, False),
    "every tool": ("fleet.call", {"fleet.call": ONE}, False),
    "the tool before every tool": (
        "fleet.call",
        {TOOL: ONE, "fleet.call": OTHERS},
        True,
    ),
    "built in": ("fleet.call", {}, True),
    "built in over a stored none": ("fleet.call", {TOOL: NONE}, True),
    "stored before built in": ("fleet.call", {TOOL: ONE}, True),
    "outer and inner": (OUTER, {OUTER: ONE, TOOL: ONE}, False),
    "inner alone": (OUTER, {TOOL: ONE}, False),
    "outer and every tool": (OUTER, {OUTER: ONE, "fleet.call": ONE}, False),
    "outer and built in": (OUTER, {OUTER: ONE}, True),
}


def _asked(op_id: str) -> dict[str, Any]:
    return CALL if op_id == "fleet.call" else CREATE


@pytest.mark.parametrize("kind", KINDS)
def test_the_approval_counts_at_the_connector_under_each_kind_of_rule(
    kind: str,
) -> None:
    op_id, rules, built_in = KINDS[kind]
    host, keeper = _host(rules, built_in=built_in)
    ref = host.planned(op_id, _asked(op_id))
    host.approve(ref, "operator")
    done = host.confirm(op_id, _asked(op_id), ref)
    assert done.code == "OK", done
    assert [said.person for said in keeper.said] == ["person:ed"]
    assert host.connector.sent == [("business-process", "create", CREATE)]


def test_what_a_run_asks_for_is_judged_by_its_own_built_in_rule() -> None:
    host, keeper = _host({}, effects={"create": Effect.WRITE})
    host.trusted = False
    with agent_run():
        ref = host.planned("fleet.call", CALL)
    host.approve(ref, "operator")
    with agent_run():
        done = host.confirm("fleet.call", CALL, ref)
    assert done.code == "OK", done
    assert [said.person for said in keeper.said] == ["person:ed"]


def test_a_rule_that_changed_after_the_plan_was_used_lets_no_call_leave() -> None:
    """The rule of now is asked, so a stricter one still counts at the last moment."""
    host, keeper = _host({TOOL: ONE})
    ref = host.planned("fleet.call", CALL)
    host.approve(ref, "operator")
    consume = host.services.plans.consume

    async def then_stricter(*args: Any, **facts: Any) -> Any:
        refused = await consume(*args, **facts)
        host.rules[TOOL] = OTHERS
        return refused

    host.services.plans.consume = then_stricter  # type: ignore[method-assign]
    assert host.confirm("fleet.call", CALL, ref).code != "OK"
    assert keeper.said == [] and host.connector.sent == []
