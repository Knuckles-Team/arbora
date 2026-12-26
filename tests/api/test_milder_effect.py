"""An approval for a stricter effect covers a milder one (ARBORA-OPS-R918.54).

The invoke pipeline, the plan store and the decision of an approver are the real ones.
"""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.error_texts import (
    CONNECTOR_CHANGED,
    CONNECTOR_UNREAD,
    STALE_REASONS,
    TOOL_CHANGED,
)
from arbora.api.errors import _DETAIL_PROJECTORS, ArboraErrorCode
from arbora.api.invoke.milder_effect import changed_meanwhile
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import Confirm, Effect
from arbora.core.connector_calls import bound_tool
from arbora.fleet.not_ready import refuse_not_ready
from tests.api.test_inner_calls import CALL, CREATE, RULE, TOOL, _Host
from tests.api.test_invoke_governance import fleet_decision

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.54")
SENT = [("business-process", "create", CREATE)]


def _approved(built_in: bool) -> tuple[_Host, str]:
    rules = {} if built_in else {TOOL: RULE}
    host = _Host(rules, {"create": Effect.DESTRUCTIVE}, built_in=built_in)
    ref = host.planned("fleet.call", CALL)
    host.approve(ref, "operator" if built_in else "editors")
    return host, ref


@pytest.mark.parametrize("built_in", [True, False], ids=["built in", "stored rule"])
@pytest.mark.parametrize("now", [Effect.WRITE, Effect.READ])
def test_what_was_approved_as_destructive_runs_as_a_milder_call(
    now: Effect, built_in: bool
) -> None:
    host, ref = _approved(built_in)
    host.effects["create"] = now
    done = host.confirm("fleet.call", CALL, ref)
    assert done.code == "OK", done
    # A repetition answers what the first one did, whatever the tool says by then.
    assert host.confirm("fleet.call", CALL, ref).code == "OK"
    assert host.connector.sent == SENT


def test_a_milder_effect_does_not_replace_the_decision() -> None:
    host = _Host({TOOL: RULE}, {"create": Effect.DESTRUCTIVE})
    ref = host.planned("fleet.call", CALL)
    host.effects["create"] = Effect.WRITE
    waiting = host.confirm("fleet.call", CALL, ref)
    assert (waiting.code, host.connector.sent) == ("APPROVAL_REQUIRED", [])


_STRICTER_NOW: dict[str, tuple[str, Any]] = {
    "definition": ("definition", "second"),
    "only a person": ("only_a_person", True),
    "pays": ("pays", True),
}


@pytest.mark.parametrize("change", ["arguments", "definition", "only a person", "pays"])
def test_everything_else_stays_as_it_was_approved(change: str) -> None:
    host, ref = _approved(built_in=False)
    host.effects["create"] = Effect.WRITE
    params: dict[str, Any] = CALL
    if change == "arguments":
        params = {**CALL, "arguments": {"definition": {"name": "another report"}}}
    else:
        name, value = _STRICTER_NOW[change]
        setattr(host, name, value)
    refused = host.confirm("fleet.call", params, ref)
    assert refused.code in {"PLAN_MISMATCH", "PLAN_STALE"}, refused
    assert host.connector.sent == []


def test_a_stricter_effect_than_the_approved_one_asks_again() -> None:
    host = _Host({TOOL: RULE}, {"create": Effect.WRITE})
    ref = host.planned("fleet.call", CALL)
    host.effects["create"] = Effect.DESTRUCTIVE
    refused = host.confirm("fleet.call", CALL, ref)
    assert refused.code in {"PLAN_MISMATCH", "PLAN_STALE", "APPROVAL_REQUIRED"}
    assert host.connector.sent == []


@pytest.mark.parametrize(("then", "sent"), [(Effect.WRITE, SENT), (Effect.ADMIN, [])])
def test_the_last_look_before_the_call_follows_the_same_rule(
    then: Effect, sent: list[Any]
) -> None:
    host, ref = _approved(built_in=False)
    consume = host.services.plans.consume

    async def consumed(*args: Any, **facts: Any) -> Any:
        answer = await consume(*args, **facts)
        host.effects["create"] = then
        return answer

    host.services.plans.consume = consumed  # type: ignore[method-assign]
    done = host.confirm("fleet.call", CALL, ref)
    assert (done.code == "OK") is bool(sent), done
    assert host.connector.sent == sent


def _decision(**said: Any) -> Any:
    unproven = {
        "release": "unproven",
        "definition": bound_tool("first", "r1"),
        "address": "one",
    }
    return fleet_decision(**{**unproven, **said})


PROVEN = {
    "release": "",
    "secret_arguments": frozenset({"token"}),
    "plain_arguments": frozenset({"wallet_token"}),
}


@pytest.mark.spec("ARBORA-FLEET-R101.55")
def test_the_proof_of_the_same_release_may_come_while_a_call_is_checked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Else the first call after a start is refused for nothing that a person did."""
    caplog.set_level("INFO")
    assert changed_meanwhile(_decision(), _decision(**PROVEN)) is None
    assert (
        "changed=release,secret_arguments,plain_arguments goes_on=True" in caplog.text
    )


@pytest.mark.spec("ARBORA-FLEET-R101.55")
@pytest.mark.parametrize(
    ("now", "named"),
    [
        ({"definition": bound_tool("first", "r2")}, "definition"),
        ({"definition": bound_tool("second", "r1")}, "definition"),
        ({"effect": Effect.DESTRUCTIVE, "confirm": Confirm.PLAN}, "effect"),
        ({"address": "another"}, "address"),
        ({"required_scopes": frozenset({"more"})}, "required scopes"),
        ({"fixed_values": frozenset({("mode", "all")})}, "fixed values"),
        ({"pays": True}, "pays"),
        ({"confirm_argument": True}, "confirm argument"),
        ({"subject_id": "another"}, "subject id"),
    ],
)
@pytest.mark.parametrize("proof", [PROVEN, {}], ids=["with the proof", "alone"])
def test_any_other_change_is_refused_and_named(
    proof: dict[str, Any], now: dict[str, Any], named: str
) -> None:
    before = _decision(pays=False)
    refused = changed_meanwhile(before, _decision(**{"pays": False, **proof, **now}))
    assert refused is not None and refused.code == "UNAVAILABLE"
    told = _DETAIL_PROJECTORS[ArboraErrorCode.UNAVAILABLE](refused.details)
    assert told["reason"] == "changed_while_it_was_checked"
    assert named in told["next_step"]


@pytest.mark.spec("ARBORA-OPS-R918.18.1")
def test_another_list_of_identifiers_after_the_proof_is_a_change() -> None:
    now = _decision(**{**PROVEN, "plain_arguments": frozenset({"token"})})
    refused = changed_meanwhile(_decision(**PROVEN), now)
    assert refused is not None
    assert "plain arguments" in str(refused.details["next_step"])


@pytest.mark.spec("ARBORA-FLEET-R101.55")
def test_a_lost_proof_is_a_change() -> None:
    assert changed_meanwhile(_decision(**PROVEN), _decision()) is not None


@pytest.mark.parametrize("text", [TOOL_CHANGED, CONNECTOR_CHANGED, CONNECTOR_UNREAD])
def test_a_stale_plan_tells_its_person_why(text: str) -> None:
    told = _DETAIL_PROJECTORS[ArboraErrorCode.PLAN_STALE]({"reason": text})
    assert told == {"reason": STALE_REASONS[text], "next_step": text}


def _refused_as_not_ready() -> dict[str, Any]:
    with pytest.raises(OperationRefused) as refused:
        refuse_not_ready("crm")
    return _DETAIL_PROJECTORS[ArboraErrorCode.UNAVAILABLE](refused.value.details)


def test_a_connector_that_is_being_read_says_so() -> None:
    told = _refused_as_not_ready()
    assert told["reason"] == "connector_is_being_read"
    assert told["retry_after_s"] == 1
    assert "try again" in told["next_step"]
