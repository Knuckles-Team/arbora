"""What arbora approves in the place of one person, through the pipeline (R918.29)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_inner_calls import CREATE, RULE, TOOL, _Host

from arbora.access.approval_decision import AUTO_APPROVED
from arbora.access.bypass_approvals import remind
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.ops import approvals
from arbora.api.registry import Effect
from arbora.core.bypass_answers import call_answers
from arbora.run_origin import agent_run
from arbora.security.actor_context import SessionUse
from tests.access.bypass_support import allow, forbid, switched_on

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29")

DAY = 24 * 3_600_000
BOTH = {"workflows.create": RULE, TOOL: RULE}
OPERATORS = {**RULE, "origin": "operator"}
TWO = {**RULE, "two_person": True}
TWO_FOR_BOTH = {"workflows.create": TWO, TOOL: TWO}
GRAVE = {"create": Effect.DESTRUCTIVE}


def _session(**changes: Any) -> Any:
    """The verified session of the person's own login over their editor."""
    actor = {
        "actor_id": "person:ed",
        "actor_type": "human",
        "authenticated": True,
        "verified_service": False,
        "delegated": False,
        "asked_through": "editor",
        "used_by": SessionUse.REQUEST,
    }
    names = {"tenant": "tenant:one"}
    of_session = {key: changes.pop(key) for key in tuple(changes) if key in names}
    return SimpleNamespace(
        actor=SimpleNamespace(**{**actor, **changes}), **{**names, **of_session}
    )


class Unreadable(dict[str, Any]):
    """The rules of an engine that does not answer."""

    def get(self, *_args: Any) -> Any:
        raise ConnectionError("no engine")


class Mode:
    """A host, its folder and the person's own calls."""

    def __init__(self, folder: Path, rules: Any = None, **options: Any) -> None:
        self.folder = folder
        self.host = _Host(
            BOTH if rules is None else rules,
            GRAVE,
            bypass_folder=folder,
            **options,
        )
        self.as_session(_session())

    def as_session(self, session: Any) -> None:
        self.host.asker = {
            "principal": session.actor.actor_id,
            "session": session,
            "credential_kind": "bearer",
        }

    def on(self, *, since: int = 0, person: str = "person:ed") -> None:
        self.host.leases.clock.now += since
        allow(self.folder, self.host.leases.clock(), person)
        switched_on(self.host.bypass.switch, person)

    def off(self) -> None:
        forbid(self.folder)

    def run(self) -> Any:
        ref = self.host.planned("workflows.create", CREATE)
        return ref, self.host.confirm("workflows.create", CREATE, ref)

    @property
    def sent(self) -> int:
        return len(self.host.connector.sent)


@pytest.fixture
def mode(tmp_path: Path) -> Any:
    made = Mode(tmp_path / "bypass")
    yield made
    made.off()


def test_a_request_of_the_person_runs_and_is_recorded_as_no_decision(
    mode: Mode,
) -> None:
    _ref, waiting = mode.run()
    assert waiting.code == "APPROVAL_REQUIRED" and mode.sent == 0
    mode.on()
    ref, done = mode.run()
    assert done.code == "OK" and mode.sent == 1
    [row] = mode.host.records.rows.values()
    assert (row["decision"], row["approver"]) == (AUTO_APPROVED, "person:ed")
    # The record says whose switch it was, and from when until when it is good.
    assert row["since_ms"] <= row["at_ms"] < row["until_ms"]
    assert (row["approval_id"], row["op"], row["rule"]) == (
        ref,
        "workflows.create",
        "read",
    )


def test_also_an_agent_run_in_the_persons_own_session(mode: Mode) -> None:
    mode.as_session(_session(used_by=SessionUse.RUN))
    with agent_run(), call_answers() as whose:
        assert mode.run()[1].code == "APPROVAL_REQUIRED"
        assert whose.bypass == []
        mode.on()
        assert mode.run()[1].code == "OK"
    assert (whose.bypass, whose.approved) == (["person:ed"], [])


@pytest.mark.parametrize(
    "other",
    [
        {"asked_through": "another-client"},
        {"asked_through": ""},
        {"actor_id": "person:other"},
        {"actor_type": "service", "verified_service": True},
        {"actor_type": "agent"},
        # A passed-on request, a run taken up again and a session that says nothing.
        {"delegated": True},
        {"used_by": SessionUse.TAKEN_UP},
        {"used_by": SessionUse.UNKNOWN},
        {"authenticated": False},
        {"tenant": "tenant:two"},
    ],
)
def test_nobody_else_and_no_other_way_is_covered(
    mode: Mode, other: dict[str, Any]
) -> None:
    mode.on()
    mode.as_session(_session(**other))
    assert mode.run()[1].code == "APPROVAL_REQUIRED"
    assert mode.sent == 0 and mode.host.records.rows == {}


@pytest.mark.spec("ARBORA-OPS-R918.2.1")
@pytest.mark.parametrize(
    "rules",
    [{"workflows.create": OPERATORS, TOOL: RULE}, {TOOL: OPERATORS}],
    ids=["of the operation", "of the called tool alone"],
)
def test_the_same_rule_from_an_operator_stands_above_the_bypass(
    tmp_path: Path, rules: Any
) -> None:
    """Both rules say the same; only who wrote them differs."""
    default = Mode(tmp_path / "one")
    default.on()
    default.run()
    assert default.sent == 1
    mode = Mode(tmp_path / "two", rules=rules)
    mode.on()
    assert mode.run()[1].code == "APPROVAL_REQUIRED"
    assert mode.sent == 0 and mode.host.records.rows == {}
    # Neither does it cover the agent that runs in the person's own session.
    mode.as_session(_session(used_by=SessionUse.RUN))
    assert mode.run()[1].code == "APPROVAL_REQUIRED" and mode.sent == 0


def test_a_person_who_is_no_longer_active_is_not_covered(mode: Mode) -> None:
    mode.on(person="person:gone")
    mode.as_session(_session(actor_id="person:gone"))
    assert mode.run()[1].code == "APPROVAL_REQUIRED" and mode.sent == 0


def test_a_call_that_only_a_person_approves_waits(mode: Mode) -> None:
    mode.on()
    mode.host.only_a_person = True
    assert mode.run()[1].code == "APPROVAL_REQUIRED" and mode.sent == 0


@pytest.mark.parametrize(
    "grant",
    [
        {"only_a_person": "yes"},
        {"only_a_person": None},
        {"gate_two_person": True},
        {"gate_by_operator": True},
        {"gate_by_operator": None},
        {"op_id": "payment.send"},
        {"pays": "yes"},
        {"inner": '{"only_a_person": true, "pays": false}'},
        {"inner": '{"only_a_person": false, "pays": true}'},
        # An act that approves something or changes what arbora trusts.
        {"op_id": "eg.graph.FinanceOrderPromote"},
        {"op_id": "eg.coordination.DecisionLog"},
        {"op_id": "skills.tier.promote"},
        {"op_id": "policy.review.approve"},
    ],
)
def test_what_arbora_never_approves_by_itself(grant: dict[str, Any]) -> None:
    from arbora.api.domain.finance import money_operations
    from arbora.api.invoke.plan import _only_a_person

    if "op_id" in grant:
        grant = {**grant, "op_id": min(money_operations.MONEY_OPERATIONS)}
    left = {
        "only_a_person": "",
        "pays": "",
        "op_id": "fleet.call",
        "gate_by_operator": False,
    }
    assert _only_a_person({**left, **grant}) is True
    assert _only_a_person(left) is False


def test_what_waited_before_stays_waiting(mode: Mode) -> None:
    ref = mode.host.planned("workflows.create", CREATE)
    mode.on(since=1)
    mode.host.leases.clock.now += 10
    waiting = mode.host.confirm("workflows.create", CREATE, ref)
    assert waiting.code == "APPROVAL_REQUIRED" and mode.sent == 0


def test_without_the_record_nothing_runs(
    mode: Mode, monkeypatch: pytest.MonkeyPatch
) -> None:
    mode.on()

    async def lost(*_args: Any) -> None:
        raise ConnectionError("no engine")

    monkeypatch.setattr(mode.host.records, "create", lost)
    assert mode.run()[1].code == "APPROVAL_REQUIRED" and mode.sent == 0


def test_switched_off_the_next_request_waits(mode: Mode) -> None:
    mode.on()
    assert mode.run()[1].code == "OK"
    mode.off()
    assert mode.run()[1].code == "APPROVAL_REQUIRED" and mode.sent == 1


def test_a_missing_rule_is_named_in_the_record(tmp_path: Path) -> None:
    mode = Mode(tmp_path / "bypass", rules={})
    mode.on()
    assert mode.run()[1].code == "OK"
    assert [row["rule"] for row in mode.host.records.rows.values()] == ["none"]
    mode.off()


@pytest.mark.parametrize("when", ["before the plan", "after the plan"])
def test_an_unreadable_rule_waits(tmp_path: Path, when: str) -> None:
    """It may be a rule for two people."""
    mode = Mode(tmp_path / "bypass", rules=TWO_FOR_BOTH)
    mode.on()
    if when == "before the plan":
        mode.host.rules = Unreadable()
    ref = mode.host.planned("workflows.create", CREATE)
    mode.host.rules = Unreadable()
    assert mode.host.confirm("workflows.create", CREATE, ref).code != "OK"
    assert mode.sent == 0 and mode.host.records.rows == {}
    mode.off()


@pytest.mark.parametrize(
    "rules",
    [{"workflows.create": TWO, TOOL: RULE}, {"workflows.create": TWO}, {TOOL: TWO}],
)
def test_a_rule_of_two_people_still_waits(tmp_path: Path, rules: Any) -> None:
    """Also where only one of the two operations has a rule."""
    mode = Mode(tmp_path / "bypass", rules=rules)
    mode.on()
    assert mode.run()[1].code == "APPROVAL_REQUIRED" and mode.sent == 0
    mode.off()


def _listed(mode: Mode, session: Any, **facts: Any) -> dict[str, Any]:
    from tests.api.approval_support import person_context

    who = person_context(
        mode.host.leases,
        mode.host.host,
        session.actor.actor_id,
        session=session,
        **facts,
    )
    params = {"limit": 5, "state": None}
    return dict(
        asyncio.run(approvals.handle_approvals_list(who, params, None))  # type: ignore[arg-type]
    )


def test_the_person_alone_sees_each_execution(mode: Mode) -> None:
    mode.on()
    ref, _done = mode.run()
    seen = _listed(mode, _session())
    assert [row["approval_id"] for row in seen["auto_approved"]] == [ref]
    other = _listed(mode, _session(actor_id="person:other"))
    assert "auto_approved" not in other
    mode.off()
    after = _listed(mode, _session())
    assert len(after["auto_approved"]) == 1


def test_the_person_is_reminded_once_a_day_while_it_is_on(mode: Mode) -> None:
    kept: dict[str, int] = {}
    told: list[tuple[str, str]] = []

    class Numbers:
        async def number(self, key: str) -> int:
            return kept.get(key, -DAY)

        async def raise_number(self, key: str, value: int) -> None:
            kept[key] = value

    def tick(now: int, leaves: bool = True) -> bool:
        def send(person: str, text: str) -> bool:
            told.append((person, text))
            return leaves

        return asyncio.run(remind(mode.host.bypass, lambda _t: Numbers(), send, now))

    now = mode.host.leases.clock()
    assert tick(now) is False and told == []
    mode.on()
    mode.run()
    assert tick(now, leaves=False) is False
    assert tick(now) is True and tick(now + DAY - 1) is False
    assert tick(now + DAY) is True
    # Switched on again, whoever did it: the person hears of it at the next tick.
    mode.host.leases.clock.now += 10
    mode.on()
    assert tick(now + DAY + 1) is True and tick(now + DAY + 2) is False
    person, text = told[0]
    assert person == "person:ed" and "approved 1." in text
    assert text.endswith("sudo arbora-identity bypass forbid")


def test_the_item_of_the_plan_never_reads_as_approved_by_a_person(mode: Mode) -> None:
    mode.on()
    ref, _done = mode.run()
    assert mode.host.leases.rows[approval_id_for(ref)]["status"] == "active"
    session = _session()
    roles = {"roles": ["editors"], "principal": "person:ed"}
    [item] = _listed(mode, session, engine_claims=roles)["items"]
    assert item["state"] == AUTO_APPROVED and "decided_by" not in item


@pytest.mark.parametrize("fault", [False, ConnectionError("no engine")])
def test_a_list_without_the_records_of_the_bypass_is_still_served(
    mode: Mode, fault: Any
) -> None:
    mode.on()
    mode.host.planned("workflows.create", CREATE)
    mode.host.records.guard = fault
    roles = {"roles": ["editors"], "principal": "person:ed"}
    seen = _listed(mode, _session(), engine_claims=roles)
    assert len(seen["items"]) == 1 and seen["items"][0]["state"] != AUTO_APPROVED
    assert "auto_approved" not in seen and seen["auto_approved_note"]
