"""An operator sets an approval rule, reads it and takes it back (ARBORA-OPS-R918.43).

A served arbora, its engine, a provider, a connector that destroys, and a person for whom
arbora approves. The rule stands above that, also after a restart, until it is taken back.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.test_real_boot import CONNECTOR, PROCESS_SUBJECT, ROLES, pytestmark
from tests.test_real_boot_bypass import Host, served_with_switch
from tests.test_real_boot_connector_approval import once, refusal
from tests.test_real_boot_governance import OWNER, Door, carried_out

__all__ = ["pytestmark"]

KIND = f"fleet.call:{CONNECTOR}:wipe"
RULE: dict[str, Any] = {
    "action_kind": KIND,
    "required_role": "operator",
    "quorum": 1,
    "gate_class": "production_qa",
    "expiry_ms": 3_600_000,
}
BACK: dict[str, Any] = {"action_kind": KIND}


@pytest.fixture(scope="module")
def host(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Host]:
    with served_with_switch(tmp_path_factory.mktemp("bypass") / "switch") as made:
        made.switch.on()
        yield made


def _planned(door: Door, op_id: str, params: dict[str, Any]) -> str:
    asked = refusal(door.post(op_id, {**params, "require_plan": True}, **once()))
    return str(asked["details"]["plan_ref"])


def _sent(door: Door, op_id: str, params: dict[str, Any], plan: str) -> Any:
    given = {"Arbora-Plan-Ref": plan, **once()}
    return door.post(op_id, {**params, "require_plan": True}, **given)


def _word(door: Door, approval_id: str) -> Any:
    """The answer to a yes of this person."""
    wanted = {"approval_id": approval_id}
    item = door.answer("approvals.get", wanted)["item"]
    decision = {"decision": "approved", "reason": "read"}
    decision["plan_digest"] = item["plan_digest"]
    return door.post("approvals.decide", {**wanted, **decision}, **once())


def _approve(door: Door, approval_id: str) -> None:
    done = _word(door, approval_id)
    assert done.status_code == 200, done.text


def _operators_rules(door: Door) -> dict[str, dict[str, Any]]:
    found = door.answer("approvals.rules.list", {"origin": "operator"})
    return {rule["action_kind"]: rule for rule in found["value"]["rules"]}


def _waits(answer: Any, host: Host) -> dict[str, Any]:
    said = refusal(answer)
    assert said["code"] == "APPROVAL_REQUIRED", f"{said}\n{host.held['logs']()}"
    return said


def test_a_rule_stands_above_the_bypass_until_an_operator_takes_it_back(
    host: Host,
) -> None:
    asks, other = host.person(), host.person(OWNER)
    logs = host.held["logs"]
    assert host.ask("/before").status_code == 200, logs()

    set_ = "approvals.rules.set"
    done = _sent(asks, set_, RULE, _planned(asks, set_, RULE))
    assert done.status_code == 200, f"{done.text}\n{logs()}"
    assert done.json()["result"]["value"]["above_every_bypass"] is True
    _waits(host.ask("/held"), host)

    host.restart()
    shown = _operators_rules(other)[KIND]
    assert shown["can_take_back"] and shown["above_every_bypass"], shown
    assert shown["set_by"] and shown["set_at_ms"], shown
    open_plan = host.plan("/held", asks, "wipe")
    asked = _waits(host.send(open_plan, "/held", asks, "wipe"), host)

    # The rule itself decides who lets it go: another operator, for this one act.
    remove = "approvals.rules.remove"
    plan = _planned(asks, remove, BACK)
    waiting = _waits(_sent(asks, remove, BACK, plan), host)
    _approve(other, waiting["details"]["approval_id"])
    gone = _sent(asks, remove, BACK, plan)
    assert gone.status_code == 200, f"{gone.text}\n{logs()}"

    # What was open under the rule is judged again: a yes that comes now is refused and
    # lets nothing through, and a new request has the default at once.
    late = refusal(_word(other, asked["details"]["approval_id"]))
    assert late["details"]["reason"] == "approval_content_changed", late
    stale = refusal(host.send(open_plan, "/held", asks, "wipe"))
    assert stale["code"] == "PLAN_STALE", stale
    assert "/held" not in host.done()
    assert host.ask("/after").status_code == 200, logs()
    host.restart()
    assert KIND not in _operators_rules(other)
    assert host.ask("/later").status_code == 200, logs()


def test_a_default_that_was_replaced_comes_back(host: Host) -> None:
    """Arbora's own rule for an operation of its own stands there again, as arbora's."""
    kind = "policy.action_rules.remove"
    asks, other = host.person(), host.person(OWNER)
    rule = {**RULE, "action_kind": kind}

    def stands() -> dict[str, Any]:
        after = ""
        found: dict[str, dict[str, Any]] = {}
        while True:
            page = other.answer("approvals.rules.list", {"after": after})["value"]
            found |= {each["action_kind"]: each for each in page["rules"]}
            after = page["next"]
            if not after:
                return found[kind]

    before = stands()
    assert before["origin"] == "default", before
    set_, remove = "approvals.rules.set", "approvals.rules.remove"
    done = _sent(asks, set_, rule, _planned(asks, set_, rule))
    assert done.status_code == 200, done.text
    assert stands()["origin"] == "operator"
    back = {"action_kind": kind}
    plan = _planned(asks, remove, back)
    waiting = _waits(_sent(asks, remove, back, plan), host)
    _approve(other, waiting["details"]["approval_id"])
    assert _sent(asks, remove, back, plan).status_code == 200
    assert stands() == before


def _service(host: Host) -> Door:
    """A service with every right that an operator has."""
    roles = (*ROLES, "approvals:decide", "operator")
    held = {"email": False, "roles": roles, "client": PROCESS_SUBJECT}
    issuer = host.held["issuer"]
    return Door(host.held, lambda: str(issuer.token(PROCESS_SUBJECT, **held)))


#: The operator's own login over the client of an agent, and a service.
OTHERS = ("agent", "service")


@pytest.mark.parametrize("who", OTHERS)
@pytest.mark.parametrize("op_id", ["approvals.rules.set", "approvals.rules.remove"])
def test_no_agent_and_no_service_changes_a_rule(
    host: Host, who: str, op_id: str
) -> None:
    door = {
        "agent": host.person(client="assistant"),
        "service": _service(host),
    }[who]
    params = {"approvals.rules.set": RULE, "approvals.rules.remove": BACK}[op_id]
    refused = carried_out(door, op_id, params, **once())
    assert refused.status_code == 403, refused.text
    assert KIND not in _operators_rules(host.person(OWNER))


@pytest.mark.spec("ARBORA-OPS-R863")
def test_the_engine_keeps_the_approval_of_a_recommendation_as_its_person(
    host: Host,
) -> None:
    """The engine names who approved; no agent of that person and no service approves."""
    op_id = "decide.recommendation.approve"
    params = {"record_id": "recommendation-1", "record_digest": "a" * 64}
    for refused in (
        carried_out(host.person(client="assistant"), op_id, params, **once()),
        carried_out(_service(host), op_id, params, **once()),
    ):
        assert refused.status_code == 403, refused.text
    done = carried_out(host.person(OWNER), op_id, params, **once())
    assert done.status_code == 200, f"{done.text}\n{host.held['logs']()}"
    approval = done.json()["result"]["value"]["approval"]
    assert approval["subject"] == {"approves": "record", **params}
    assert approval["approval_ref"], approval
