"""The approval is asked for again when the connector call leaves, by the same rule.

A plan is gated by the rule of the called tool, by the one of ``fleet.call``, by the
built-in one, or by the rules of an outer operation and its inner call. The check at the
connector has to find the same rule, or a valid approval does not count there.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from arbora.api.domain.fleet.approval_scope import VOUCHERS_BINDING
from arbora.api.registry import Effect
from arbora.fleet import release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.mcp_server.approval_proofs import LateApprovals
from arbora.run_origin import agent_run
from arbora.security.actor_context import SessionUse
from tests.api.test_bypass_approvals import DAY, Mode, Unreadable, _session
from tests.api.test_inner_calls import CALL, CREATE, RULE, TOOL, _Host
from tests.fleet.test_only_a_person import OWN, PROOF, _declared, _money_tools

pytestmark = pytest.mark.spec("ARBORA-FLEET-R103.5")

ONE = {**RULE, "approver_roles": ["operator"]}
TWO = {**ONE, "two_person": True}
OTHERS = {**RULE, "approver_roles": ["others"]}
NONE = {"gate": "none"}
OUTER = "workflows.create"


class _Keeper:
    """Asks for the approval as a proof and a voucher do, when the call leaves."""

    def __init__(self) -> None:
        self.late = LateApprovals()
        self.said: list[Any] = []
        #: What a test puts in the place of the caller's own in what is asked at the connector.
        self.changes: dict[str, Any] = {}

    def covers(self, _tenant: str, _connector: str) -> bool:
        return True

    @contextlib.asynccontextmanager
    async def opened(self, plan: Any, *_call: Any, **_more: Any) -> AsyncIterator[str]:
        self.said.append(await self.late.approved(replace(plan, **self.changes)))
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
    host.connector.effect = host.services.fleet_effect  # type: ignore[attr-defined]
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


def _at_the_connector(host: _Host, change: Callable[[], None]) -> None:
    """``change`` happens when arbora's last look at the plan is over."""
    forward = host.connector.call

    async def then(*args: Any, **facts: Any) -> Any:
        change()
        return await forward(*args, **facts)

    host.connector.call = then  # type: ignore[method-assign]


def test_a_rule_that_changed_after_the_plan_was_used_lets_no_call_leave() -> None:
    """The rule of now is asked, so a stricter one still counts at the last moment."""
    host, keeper = _host({TOOL: ONE})
    ref = host.planned("fleet.call", CALL)
    host.approve(ref, "operator")
    _at_the_connector(host, lambda: host.rules.update({TOOL: OTHERS}))
    assert host.confirm("fleet.call", CALL, ref).code != "OK"
    assert keeper.said == [] and host.connector.sent == []


@pytest.fixture
def stood_in(tmp_path: Path) -> Iterator[tuple[Mode, _Keeper]]:
    """The person switched on that arbora approves in their place (ARBORA-OPS-R918.29)."""
    mode = Mode(tmp_path / "bypass")
    mode.host, keeper = _host({TOOL: ONE}, bypass_folder=mode.folder)
    mode.as_session(_session())
    mode.on()
    yield mode, keeper
    mode.off()


@pytest.mark.spec("ARBORA-FLEET-R103.7")
def test_what_arbora_approved_itself_is_named_as_that(
    stood_in: tuple[Mode, _Keeper],
) -> None:
    mode, keeper = stood_in
    ref = mode.host.planned("fleet.call", CALL)
    assert mode.host.confirm("fleet.call", CALL, ref).code == "OK"
    ((person, standing, sole),) = [
        (said.person, said.standing, said.sole_approver) for said in keeper.said
    ]
    assert (person, standing, sole) == ("person:ed", True, False)
    assert mode.sent == 1


CHANGES: dict[str, Callable[[Mode], object]] = {
    "switched off": lambda mode: mode.off(),
    "for two people": lambda mode: mode.host.rules.update({TOOL: TWO}),
    "only a person": lambda mode: setattr(mode.host, "only_a_person", True),
    "another definition": lambda mode: setattr(mode.host, "definition", "second"),
    "unreadable rule": lambda mode: setattr(mode.host, "rules", Unreadable()),
}


@pytest.mark.spec("ARBORA-FLEET-R103.7")
@pytest.mark.parametrize("change", CHANGES)
def test_what_changed_before_the_call_leaves_takes_the_approval_back(
    stood_in: tuple[Mode, _Keeper], change: str
) -> None:
    mode, keeper = stood_in
    ref = mode.host.planned("fleet.call", CALL)
    _at_the_connector(mode.host, lambda: CHANGES[change](mode) and None)
    assert mode.host.confirm("fleet.call", CALL, ref).code != "OK"
    assert keeper.said == [] and mode.sent == 0


OTHER_WAYS: dict[str, dict[str, Any]] = {
    "another person": {"actor_id": "person:other"},
    "a service": {"actor_type": "service", "verified_service": True},
    "an agent": {"actor_type": "agent"},
    "a delegated session": {"delegated": True},
    "a run taken up again": {"used_by": SessionUse.TAKEN_UP},
    "a session that says nothing": {"used_by": SessionUse.UNKNOWN},
    "an unnamed client": {"asked_through": "another-client"},
    "an unknown client": {"asked_through": ""},
    "nobody signed in": {"authenticated": False},
    "another tenant": {"tenant": "tenant:two"},
}


@pytest.mark.spec("ARBORA-FLEET-R103.7")
@pytest.mark.parametrize("way", OTHER_WAYS)
def test_only_the_persons_own_session_gets_the_call_signed(
    stood_in: tuple[Mode, _Keeper], way: str
) -> None:
    """The connector does not check this, so arbora does it when the call leaves."""
    mode, keeper = stood_in
    keeper.changes["session"] = _session(**OTHER_WAYS[way])
    ref = mode.host.planned("fleet.call", CALL)
    assert mode.host.confirm("fleet.call", CALL, ref).code != "OK"
    assert len(mode.host.records.rows) == 1  # the plan was used and arbora approved it
    assert keeper.said == [] and mode.sent == 0


@pytest.mark.spec("ARBORA-FLEET-R103.7")
def test_a_switch_that_ends_before_the_call_leaves_signs_nothing(
    stood_in: tuple[Mode, _Keeper],
) -> None:
    mode, keeper = stood_in
    ref = mode.host.planned("fleet.call", CALL)

    def later() -> None:
        mode.host.leases.clock.now += 2 * DAY

    _at_the_connector(mode.host, later)
    assert mode.host.confirm("fleet.call", CALL, ref).code != "OK"
    assert keeper.said == [] and mode.sent == 0


def _document(doctype: str, **more: Any) -> dict[str, Any]:
    return {"doctype": doctype, "name": "DOC-1", **more}


#: A general tool posts a payment or a note, and only its arguments say which.
POSTS = [
    *(
        (f"erpnext_{verb}_document", _document(kind))
        for verb in ("submit", "amend", "cancel")
        for kind in ("Payment Entry", "Payroll Entry", "Sales Invoice", "Journal Entry")
    ),
    ("erpnext_submit_document", _document("Not Known To Arbora")),
    ("erpnext_submit_document", {"doctype": "Payment Entry", "names": ["A", "B"]}),
    ("erpnext_run_document_method", _document("Journal Entry", method="submit")),
    ("erpnext_call_method", {"method": "frappe.client.submit"}),
    *((tool, {}) for tool in _money_tools()),
]


@pytest.mark.spec("ARBORA-FLEET-R103.7")
@pytest.mark.parametrize("destroys", [True, False])
def test_arbora_signs_no_money_by_itself(
    tmp_path: Path, destroys: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library asks nothing for a tool that does not say that it destroys."""
    monkeypatch.setattr(release_proof, "proven_evidence", lambda _server: PROOF)
    tools = {tool for tool, _ in POSTS} | {"delete_note"}
    calls = AskedCalls(
        lambda _: "", _declared(effects=dict.fromkeys(tools, "irreversible"))
    )
    mode = Mode(tmp_path / "bypass")
    mode.host, keeper = _host(
        {"fleet.call": ONE},
        effects=dict.fromkeys(tools, Effect.DESTRUCTIVE),
        bypass_folder=mode.folder,
    )
    mode.as_session(_session())
    decided = mode.host.services.fleet_effect

    async def effect(op: Any, params: Any, caller: Any) -> Any:
        """What the gateway says when the call leaves, by the rule that is served."""
        asked = (params["server"], params["tool"], destroys, params["arguments"])
        now = await decided(op, params, caller)
        return replace(now, only_a_person=calls.only_a_person(*asked))

    mode.host.connector.effect = effect  # type: ignore[attr-defined]
    mode.on()
    try:
        for tool, arguments in POSTS:
            call = {"server": OWN, "tool": tool, "arguments": arguments}
            ref = mode.host.planned("fleet.call", call)
            assert mode.host.confirm("fleet.call", call, ref).code != "OK", call
        assert keeper.said == [] and mode.sent == 0
        call = {"server": OWN, "tool": "delete_note", "arguments": {}}
        ref = mode.host.planned("fleet.call", call)
        assert mode.host.confirm("fleet.call", call, ref).code == "OK"
        assert mode.sent == 1
    finally:
        mode.off()
