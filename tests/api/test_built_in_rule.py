"""A connector call that no approval rule covers asks one person (ARBORA-OPS-R918.28)."""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from _support import make_verified_caller
from test_inner_calls import CREATE, NONE, RULE, TOOL, _Host, _shown

from arbora.access.fixed_values import fixed_values
from arbora.access.shown_arguments import shown_plan_arguments
from arbora.api.errors import FleetRefusal, _policy_details, to_envelope
from arbora.api.invoke.action_class import action_class
from arbora.api.invoke.attended import with_own_client
from arbora.api.invoke.gate_class import GateUnreadable, current_gate, resolve_gate
from arbora.api.invoke.inner_calls import InnerPlan, gate_key
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.core.connector_calls import connector_mark, mark_connector_call
from arbora.fleet import asked_calls
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.child_payload_bounds import _child_failure_result
from arbora.fleet.gateway_ops import ConfirmingTools, FleetGateway
from arbora.fleet.listed_servers import always_ask
from arbora.run_origin import agent_run
from tests._stated_calls import stated_packs

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.28")

ERASE = {"server": "shop", "tool": "erase", "arguments": {"id": "7"}}
ERASE_CLASS = action_class("fleet.call", ERASE)


def test_an_uncovered_call_waits_for_one_person_and_runs_once() -> None:
    host = _Host({}, {"erase": Effect.DESTRUCTIVE}, built_in=True)
    ref = host.planned("fleet.call", ERASE)
    waiting = host.confirm("fleet.call", ERASE, ref)
    assert waiting.code == "APPROVAL_REQUIRED"
    assert waiting.details["approver_roles"] == ["operator"]
    grant = host.leases.rows[waiting.details["approval_id"]]["grant"]
    assert (grant["gate_source"], grant["gate_class"]) == ("builtin", "production_qa")
    host.approve(ref, "operator")
    assert host.confirm("fleet.call", ERASE, ref).code == "OK"
    host.confirm("fleet.call", ERASE, ref)
    other = {**ERASE, "arguments": {"id": "8"}}
    changed = host.planned("fleet.call", ERASE)
    host.approve(changed, "operator")
    assert host.confirm("fleet.call", other, changed).code == "PLAN_MISMATCH"
    assert host.connector.sent == [("shop", "erase", {"id": "7"})]


@pytest.mark.spec("ARBORA-OPS-R009.16")
@pytest.mark.parametrize("restarted", [False, True])
def test_a_refused_attempt_with_other_arguments_costs_nothing(restarted: bool) -> None:
    """The approved call still runs once, also after arbora died in between."""
    host = _Host({}, {"erase": Effect.DESTRUCTIVE}, built_in=True)
    ref = host.planned("fleet.call", ERASE)
    host.approve(ref, "operator")
    other = {**ERASE, "arguments": {"id": "8"}}
    entries = len(host.audit.events)
    for _ in range(2):
        assert host.confirm("fleet.call", other, ref).code == "PLAN_MISMATCH"
    assert host.journal.rows == {} and host.status(ref) == "active"
    # Each attempt is in the audit, under an id of its own.
    assert len({event["request_id"] for event in host.audit.events[entries:]}) == 2
    if restarted:
        host.restart()
    assert host.confirm("fleet.call", ERASE, ref).code == "OK"
    assert host.confirm("fleet.call", other, ref).code != "OK"
    assert host.connector.sent == [("shop", "erase", {"id": "7"})]


@pytest.mark.spec("ARBORA-OPS-R009.16")
def test_a_plan_that_can_not_be_read_refuses_and_costs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The engine fails while arbora compares the call with the approved one."""
    host = _Host({}, {"erase": Effect.DESTRUCTIVE}, built_in=True)
    ref = host.planned("fleet.call", ERASE)
    host.approve(ref, "operator")

    async def failing(*_asked: Any) -> Any:
        raise ConnectionError("the engine is gone")

    with monkeypatch.context() as patch:
        patch.setattr(host.services.plans, "validate", failing)
        refused = host.confirm("fleet.call", ERASE, ref)
    assert (refused.code, host.connector.sent) == ("UNAVAILABLE", [])
    assert host.journal.rows == {} and host.status(ref) == "active"
    assert host.confirm("fleet.call", ERASE, ref).code == "OK"


def test_a_money_tool_stays_refused_without_a_rule() -> None:
    host = _Host({}, {"erase": Effect.DESTRUCTIVE}, built_in=False)
    ref = host.planned("fleet.call", ERASE)
    refused = host.confirm("fleet.call", ERASE, ref)
    assert refused.details["reason"] == "no approval rule covers this operation"
    assert "approval_id" not in refused.details and host.connector.sent == []


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_a_refusal_without_a_rule_says_what_would_help() -> None:
    from arbora.api.invoke.plan import PlanBinding, _no_gate_refusal

    def where(op_id: str, pays: str = "", inner: str = "") -> str:
        binding = PlanBinding(op_id, "d", "p", "t", "r", "g", "destructive", "plan")
        asked = replace(binding, pays=pays, inner=inner)
        return str(_no_gate_refusal(asked, "fleet.call:shop:pay").details["where"])

    assert "at the exchange or the bank" in where("orders.change")
    assert "at the exchange or the bank" in where("fleet.call", pays="yes")
    called = {"effect": "destructive", "pays": True, "built_in_rule": False}
    assert "at the exchange" in where("workflows.create", inner=json.dumps(called))
    called["built_in_rule"] = True  # the rule of the operation itself is missing
    asked = where("grave.op", inner=json.dumps(called))
    for text in (asked, where("fleet.call")):
        assert "rule for fleet.call:shop:pay with approvals.rules.set" in text


@pytest.mark.parametrize(
    ("outer", "called", "built_in", "outer_rule", "inner_rule", "source"),
    [
        # A call that a caller makes directly.
        ("fleet.call", "destructive", True, None, None, "builtin"),
        ("fleet.call", "admin", True, None, None, "builtin"),
        ("fleet.call", "destructive", True, None, RULE, "engine"),
        ("fleet.call", "destructive", True, None, NONE, "builtin"),
        ("fleet.call", "destructive", False, None, None, "default"),
        # A plain operation: the tool has the built-in rule, and a stored one of the
        # operation has to be satisfied as well.
        ("workflows.create", "destructive", True, None, None, "builtin"),
        ("workflows.create", "destructive", True, RULE, None, "builtin"),
        ("workflows.create", "destructive", True, RULE, RULE, "engine"),
        ("workflows.create", "destructive", False, RULE, None, "default"),
        ("workflows.create", "write", False, None, None, "default"),
        # The built-in rule never stands for a destructive operation or for money.
        ("grave.op", "destructive", True, None, None, "default"),
        ("grave.op", "destructive", True, NONE, None, "default"),
        ("grave.op", "destructive", True, RULE, None, "engine"),
        ("orders.change", "destructive", True, None, None, "default"),
        ("orders.change", "destructive", True, None, RULE, "default"),
        ("orders.change", "destructive", True, RULE, None, "engine"),
    ],
)
def test_where_the_built_in_rule_stands(
    outer: str,
    called: str,
    built_in: bool,
    outer_rule: Any,
    inner_rule: Any,
    source: str,
) -> None:
    rules = {outer: outer_rule, TOOL: inner_rule}

    async def read(name: str, _tenant: str) -> Any:
        rule = rules.get(name)
        # The roles agree, so that only the combination of the rules decides.
        return rule and (
            {**rule, "approver_roles": ["operator"]} if rule is RULE else rule
        )

    if outer == "fleet.call":
        op = SimpleNamespace(id=outer, effect=Effect(called), built_in_rule=built_in)
        key = gate_key(op, TOOL, "")
    else:
        grave = Effect.DESTRUCTIVE if outer == "grave.op" else Effect.WRITE
        op = SimpleNamespace(id=outer, effect=grave, built_in_rule=False)
        inner = InnerPlan("fleet.call", TOOL, called, "d", built_in_rule=built_in)
        key = gate_key(op, outer, inner.as_text())
    assert asyncio.run(current_gate(read, key, "t1")).source == source


def test_an_unreadable_answer_is_never_no_rule() -> None:
    op = SimpleNamespace(id="fleet.call", effect=Effect.DESTRUCTIVE, built_in_rule=True)
    key = gate_key(op, ERASE_CLASS, "")

    async def broken(_name: str, _tenant: str) -> Any:
        return {"gate_class": "unknown"}

    async def absent(_name: str, _tenant: str) -> Any:
        raise ConnectionError

    for reader in (broken, absent):
        with pytest.raises(GateUnreadable):
            asyncio.run(current_gate(reader, key, "t1"))
        assert asyncio.run(resolve_gate(reader, key, "t1")).source == "default"


DECLARED = {
    Effect.READ: (Effect.READ, Confirm.NONE, PrincipalRule.ANY),
    Effect.WRITE: (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY),
    Effect.ADMIN: (Effect.ADMIN, Confirm.CONSOLE, PrincipalRule.HUMAN_UNDELEGATED),
}


@pytest.mark.parametrize(
    ("server", "effect", "external_write", "asks"),
    [
        ("vault", Effect.READ, False, True),
        ("vault", Effect.WRITE, False, True),
        ("hosts", Effect.READ, False, False),
        ("hosts", Effect.WRITE, False, True),
        ("notes", Effect.READ, False, False),
        ("notes", Effect.WRITE, False, False),
        # A writing tool of an external server.
        ("notes", Effect.WRITE, True, True),
    ],
)
def test_which_calls_ask_although_the_tool_declares_less(
    monkeypatch: pytest.MonkeyPatch,
    server: str,
    effect: Effect,
    external_write: bool,
    asks: bool,
) -> None:
    monkeypatch.setattr(asked_calls, "call_needs_approval", lambda *_: external_write)
    monkeypatch.setattr(AskedCalls, "_proven", lambda *_: True)
    calls = AskedCalls(
        lambda name: {"vault": "all", "hosts": "changes"}.get(name, "none"),
        stated_packs((server, "tool")),
    )
    judged = calls.judged(server, "tool", DECLARED[effect])
    raised = (Effect.DESTRUCTIVE, Confirm.PLAN, PrincipalRule.ANY)
    assert judged == (raised if asks else DECLARED[effect])
    assert calls.built_in(server, "tool", judged[0]) is asks


def test_an_admin_tool_keeps_its_console_step_and_money_has_no_built_in_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = AskedCalls(lambda name: {"vault": "all"}.get(name, "none"), None)
    assert calls.judged("vault", "t", DECLARED[Effect.ADMIN]) == DECLARED[Effect.ADMIN]
    assert calls.built_in("vault", "t", Effect.ADMIN)
    monkeypatch.setattr(asked_calls, "moves_money", lambda *_: True)
    assert not calls.built_in("vault", "t", Effect.DESTRUCTIVE)


SCHEMA = {
    "properties": {
        "method": {"enum": ["get", "delete"]},
        "mode": {"$ref": "#/$defs/Mode"},
        "force": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
        "password": {"enum": ["blue", "green"]},
        "target": {"type": "string"},
    },
    "$defs": {"Mode": {"const": "soft"}},
}
GIVEN = {
    "method": "delete",
    "mode": "soft",
    "force": True,
    "password": "blue",
    "target": "free text",
}


def _read(arguments: dict[str, Any], secret: Any) -> dict[str, Any]:
    params = {**ERASE, "arguments": arguments}
    text = shown_plan_arguments("fleet.call", params, secret, fixed_values(SCHEMA))
    return dict(json.loads(text))


def test_an_undeclared_tool_shows_what_its_schema_fixes_and_no_free_text() -> None:
    shown = _read(GIVEN, None)
    assert shown["arguments.method"] == "delete" and shown["arguments.mode"] == "soft"
    assert shown["arguments.force"] is True
    assert shown["arguments.target"] == "[NOT_SHOWN]"
    assert "blue" not in str(shown) and "free text" not in str(shown)
    assert "does not say which values are secret" in shown["note"]
    assert "The target is not shown" in shown["note"]
    # A value that the schema does not name is free text, whatever the argument is.
    wild = _read({"method": "delete all", "force": 1}, None)
    assert wild["arguments.method"] == wild["arguments.force"] == "[NOT_SHOWN]"
    assert "note" not in _read({"method": "get"}, None)


@pytest.mark.parametrize(
    "schema",
    [
        # The definition names itself a thousand times and fixes nothing.
        {"$defs": {"a": {"anyOf": [{"$ref": "#/$defs/a"}] * 1000}}},
        {"$defs": ["a"]},
        {"$defs": {"a": {"anyOf": 7, "oneOf": {"const": 1}}}},
        {"$defs": {"a": {"enum": 7}}},
    ],
)
def test_a_schema_that_arbora_cannot_read_fixes_nothing(schema: dict[str, Any]) -> None:
    started = time.monotonic()
    named = {"x": {"$ref": "#/$defs/a"}, "y": {"anyOf": "text"}}
    assert fixed_values({"properties": named, **schema}) == frozenset()
    assert time.monotonic() - started < 1


def test_a_choice_that_the_connector_declares_as_secret_stays_masked() -> None:
    shown = _read(GIVEN, frozenset({"method", "force"}))
    assert "delete" not in str(shown["arguments.method"])
    assert shown["arguments.force"] is not True
    assert shown["arguments.target"] == "free text" and "note" not in shown


def test_a_masked_value_reaches_neither_the_item_nor_the_refusal() -> None:
    host = _Host({}, {"erase": Effect.DESTRUCTIVE}, built_in=True)
    given = {**ERASE, "arguments": {"id": "free text"}}
    ref = host.planned("fleet.call", given)
    assert "free text" not in json.dumps(_shown(host, ref))
    assert "free text" not in str(host.confirm("fleet.call", given, ref).details)


SECRET = "Correct-Horse-7431"  # sanitizer:ignore - synthetic


@pytest.mark.parametrize("effect", [Effect.READ, Effect.WRITE, Effect.DESTRUCTIVE])
@pytest.mark.parametrize("failure", [None, FleetRefusal, RuntimeError])
def test_what_a_connector_answers_is_kept_nowhere(
    caplog: pytest.LogCaptureFixture, effect: Effect, failure: Any
) -> None:
    """A tool returns a password; the first caller reads it and nobody after them."""
    host = _Host({}, {"erase": effect}, built_in=True)
    host.connector.answer = {"key": "db", "value": SECRET}
    if failure is not None:
        text = f"login failed with {SECRET}"
        host.connector.failure = (
            failure(text)
            if failure is RuntimeError
            else FleetRefusal("DENIED", "shop", "erase", detail=text)
        )
    ref = ""
    options: dict[str, Any] = {"idempotency_key": "request-1"}
    if effect is Effect.DESTRUCTIVE:
        ref = host.planned("fleet.call", ERASE)
        host.approve(ref, "operator")
        options = {"plan_ref": ref}
    with caplog.at_level("DEBUG"):
        first = host.ask("fleet.call", ERASE, **options)
        again = host.ask("fleet.call", ERASE, **options)
    assert len(host.connector.sent) == 1
    if failure is None:
        assert SECRET in str(first)
        assert again.value["already_done"] is True
        assert "not kept" in again.value["note"]
    kept = [host.journal.__dict__, host.audit.__dict__, host.leases.rows, again]
    assert SECRET not in f"{kept}" and SECRET not in caplog.text


@pytest.mark.parametrize("code", ["INDETERMINATE", "TIMEOUT"])
@pytest.mark.spec("ARBORA-FLEET-R103.6")
def test_a_lost_answer_says_what_to_check_and_with_what(code: str) -> None:
    host = _Host({}, {"erase": Effect.WRITE}, built_in=True)
    host.connector.failure = FleetRefusal(code, "shop", "erase", detail="no answer")
    reference = json.dumps(["a" * 64, 7])
    preflight = AsyncMock(return_value=reference)
    host.services = replace(host.services, audit_preflight=preflight)
    lost = host.ask("fleet.call", ERASE, idempotency_key="request-1")
    said = to_envelope(lost, op="fleet.call", request_id="r", registry_digest="d")[1]
    told = said["error"]["details"]
    assert (lost.code, told["server"], told["tool"]) == (code, "shop", "erase")
    assert told["audit_ref"] == f"arbora_audit:{'a' * 64}:7"


@pytest.mark.parametrize("fails", [False, True])
def test_an_answer_inside_another_operation_is_not_kept_either(
    caplog: pytest.LogCaptureFixture, fails: bool
) -> None:
    """The connector was asked by an operation inside this one, also in a task of its own."""
    rules = {"workflows.create": RULE, "fleet.call": RULE}
    host = _Host(rules, {"create": Effect.DESTRUCTIVE})
    host.trusted = False
    host.connector.answer = {"value": SECRET}
    if fails:
        host.connector.failure = RuntimeError(f"no login with {SECRET}")
    ref = host.planned("workflows.create", CREATE)
    host.approve(ref)
    with caplog.at_level("DEBUG"):
        host.confirm("workflows.create", CREATE, ref)
        again = host.confirm("workflows.create", CREATE, ref)
    assert len(host.connector.sent) == 1
    kept = [host.journal.__dict__, host.audit.__dict__, host.leases.rows, again]
    assert SECRET not in f"{kept}" and SECRET not in caplog.text


def test_the_mark_is_shared_with_inner_operations_tasks_and_threads() -> None:
    async def run() -> None:
        with connector_mark() as outer:
            with connector_mark() as inner:
                assert inner is outer
            await asyncio.create_task(asyncio.to_thread(mark_connector_call))
            assert outer.asked
        with connector_mark() as fresh:
            assert not fresh.asked

    asyncio.run(run())


def _seen(op_id: str, *, nested: bool = False, run: bool = False) -> bool:
    """Whether the operation may still say that its answer goes to the caller only."""
    asked = replace(make_verified_caller("example:write")(), own_request=True)
    with agent_run() if run else nullcontext():
        return bool(with_own_client(op_id, {}, asked, nested=nested).direct)


@pytest.mark.parametrize(
    ("op_id", "nested", "run", "direct"),
    [
        ("fleet.call", False, False, True),
        ("secrets.sync", False, False, True),
        ("fleet.call", True, False, False),  # inside commands.execute or a plan
        ("fleet.call", False, True, False),  # an agent run uses the same verb
        ("commands.execute", False, False, False),
        ("execution.run", False, False, False),
        ("workflows.create", False, False, False),
    ],
)
def test_which_calls_count_as_direct(
    op_id: str, nested: bool, run: bool, direct: bool
) -> None:
    assert _seen(op_id, nested=nested, run=run) is direct
    delegated = replace(
        make_verified_caller("example:write")(), own_request=True, delegated=True
    )
    assert not with_own_client(op_id, {}, delegated, nested=nested).direct
    # A plan step, a program and a tool task start from a caller that never says so.
    assert make_verified_caller("example:write")().own_request is False


@pytest.mark.parametrize(
    ("level", "direct", "refused"),
    [
        ("all", True, False),
        ("all", False, True),
        ("changes", False, False),
        ("", False, False),
    ],
)
def test_a_server_with_secrets_answers_only_a_direct_call(
    level: str, direct: bool, refused: bool
) -> None:
    sent: list[str] = []

    async def policy(_server: str, tool: str, _caller: Any) -> bool:
        sent.append(tool)
        return False

    async def missing(*_: Any) -> Any:
        raise PermissionError("no such tool")

    gateway = FleetGateway(
        tool_for=missing,
        policy_check=policy,
        delegated_call=missing,
        confirming_tools=ConfirmingTools(),
        asked_calls=AskedCalls(lambda _server: level, None),
    )
    caller = replace(make_verified_caller("example:write")(), direct=direct)
    params: dict[str, Any] = {
        "server": "vault",
        "tool": "read",
        "arguments": {"path": SECRET},
    }
    for attempt in (
        lambda: gateway.effect(None, params, caller),
        lambda: gateway.call(caller, **params, expected_effect=Effect.READ),
    ):
        with pytest.raises((OperationRefused, PermissionError)) as caught:
            asyncio.run(attempt())
        # Without the rule the call goes on, until the gateway finds no such tool.
        details = getattr(caught.value, "details", {})
        assert (details.get("reason") == "direct_call_required") is refused
        if refused:
            shown = _policy_details(details)
            assert "Call the tool directly" in str(shown)
            assert SECRET not in str(shown)


@pytest.mark.parametrize(
    "config", [SimpleNamespace(), SimpleNamespace(fleet_always_ask=None)]
)
def test_a_setting_that_cannot_be_read_refuses_every_indirect_call(config: Any) -> None:
    assert always_ask("vault", config) == "all"


@pytest.mark.parametrize("silent", [True, False])
def test_the_error_text_of_a_server_with_secrets_is_not_logged(
    caplog: pytest.LogCaptureFixture, silent: bool
) -> None:
    with connector_mark(), caplog.at_level("DEBUG"):
        mark_connector_call(silent=silent)
        _child_failure_result("vault", "read", ValueError(f"denied near {SECRET}"))
    assert (SECRET in caplog.text) is not silent


def test_the_gateway_refuses_a_general_tool_without_its_target() -> None:
    async def missing(*_: Any) -> Any:
        raise PermissionError("no such tool")

    gateway = FleetGateway(
        tool_for=missing,
        policy_check=missing,
        delegated_call=missing,
        confirming_tools=ConfirmingTools(),
    )
    params = {"server": "books", "tool": "erpnext_submit_document"}
    given = {"arguments": {"doctype": "Payment Entry"}}
    caller = make_verified_caller("example:write")()
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(gateway.effect(None, {**params, **given}, caller))
    assert refused.value.code == "INVALID_ARGUMENT"
    assert refused.value.details["field"] == "arguments.name"
