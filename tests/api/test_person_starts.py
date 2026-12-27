"""What a person starts or keeps for themselves needs no second word (ARBORA-OPS-R867.11)."""

from __future__ import annotations

import json
from dataclasses import fields
from typing import Any

import pytest
from test_approval_clients import session
from test_invoke_contract import caller as made_caller
from test_invoke_contract import engine_gate, operation, run, setup_services
from test_invoke_governance import fleet_decision

from arbora.access.person_clients import check_person_clients, person_clients
from arbora.api.invoke import invoke
from arbora.api.invoke.attended import (
    PERSON_ASKS,
    attended_refusal,
    person_asked,
    with_own_client,
)
from arbora.api.invoke.autonomy import Verdict
from arbora.api.invoke.gate_class import no_engine_answer
from arbora.api.invoke.steps import AnonymousCaller
from arbora.api.mcp.caller import VerifiedMCPCaller
from arbora.api.ops._common import Params
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, Registry, Surface
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.session import use_session

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.11")

WEB, TERMINAL = "web-client", "terminal-client"
PERSON = {"principal_kind": "human", "own_request": True, "client": WEB}
CLIENTS = frozenset({WEB})
OWN = {"scope": "principal"}


@pytest.fixture(autouse=True)
def _our_programs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", WEB)
    monkeypatch.setenv("AUTH_PERSON_CLIENTS", f'["{TERMINAL}"]')


class _Entry(Params):
    scope: str = "principal"


def _answer(
    monkeypatch: pytest.MonkeyPatch,
    op_id: str,
    facts: dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    cause: str | None = "uncalibrated",
    rule: Any = no_engine_answer,
) -> tuple[Any, list[dict[str, Any]]]:
    async def verdict(*_: Any) -> str:
        if cause == "unreadable":
            raise RuntimeError("no verdict")
        verdicts = {"allow": "allow"}
        return verdicts.get(str(cause), Verdict("require_confirmation", cause))

    shape = {"params": _Entry} if op_id == "memory.write" else {}
    services, runtime, audit, *_ = setup_services(
        operation(id=op_id, **shape), autonomy=verdict, gate_reader=rule
    )

    async def done() -> dict[str, Any]:
        return {"value": 1}

    runtime.on_dispatch = done
    answer = run(
        services,
        supplied=made_caller(**{**PERSON, **facts}),
        op_id=op_id,
        params=params,
        idempotency_key="one",
    )
    return answer, audit.events


# spec: ARBORA-OPS-R867.11
def test_the_list_is_exact() -> None:
    assert set(PERSON_ASKS) == {
        "agents.autonomy.stop",
        "agents.run",
        "agents.tasks.cancel",
        "memory.write",
        "preferences.set",
    }
    served = get_registry()
    assert all(served.get(op_id) is not None for op_id in PERSON_ASKS)


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize("op_id", sorted(PERSON_ASKS))
def test_a_person_starts_it_at_once_and_the_audit_entry_says_why(
    monkeypatch: pytest.MonkeyPatch, op_id: str
) -> None:
    answer, events = _answer(monkeypatch, op_id, {})
    assert answer.code == "OK"
    assert [each["confirmed_by"] for each in events] == ["person", "person"]


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize("op_id", sorted(PERSON_ASKS))
@pytest.mark.parametrize(
    "facts",
    [
        {"principal_kind": "service"},
        {"delegated": True},
        # A step of a plan, a schedule or another operation is nobody's own request.
        {"own_request": False},
        # Nobody can bring the answer along.
        {"own_request": False, "by_person": True},
    ],
)
def test_nobody_else_skips_the_confirmation(
    monkeypatch: pytest.MonkeyPatch, op_id: str, facts: dict[str, Any]
) -> None:
    answer, events = _answer(monkeypatch, op_id, facts)
    assert answer.code == "CONFIRMATION_REQUIRED"
    assert not any("confirmed_by" in each for each in events)


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize(
    ("facts", "code"),
    [
        ({"client": WEB}, "OK"),
        ({"client": TERMINAL}, "OK"),
        # A coding tool with the person's own token.
        ({"client": "coding-tool"}, "CONFIRMATION_REQUIRED"),
        ({"client": ""}, "CONFIRMATION_REQUIRED"),
        ({"client": WEB, "principal_kind": "service"}, "CONFIRMATION_REQUIRED"),
        ({"client": TERMINAL, "delegated": True}, "CONFIRMATION_REQUIRED"),
    ],
)
def test_only_a_program_where_a_person_writes_counts(
    monkeypatch: pytest.MonkeyPatch, facts: dict[str, Any], code: str
) -> None:
    assert _answer(monkeypatch, "agents.run", facts)[0].code == code


# spec: ARBORA-OPS-R867.11
def test_a_call_over_mcp_previews_whatever_client_the_token_names() -> None:
    """A model writes the calls there; the door leaves the client of the token out."""
    door = VerifiedMCPCaller(
        session_for_request=lambda: session(WEB),
        credential_kind_for_request=lambda: "bearer",
    )
    caller = door.caller_for_request()
    assert caller is not None and caller.principal_kind == "human"
    asked = with_own_client("agents.run", {}, caller, nested=False, clients=CLIENTS)
    assert not person_asked("agents.run", {}, asked)


# spec: ARBORA-OPS-R867.11
def test_an_empty_name_in_the_settings_is_no_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", " ")
    monkeypatch.setenv("AUTH_PERSON_CLIENTS", '["", " "]')
    assert person_clients(RuntimeConfig()) == frozenset()


@pytest.mark.spec("ARBORA-IDENTITY-R030.4.10")
@pytest.mark.spec("ARBORA-IDENTITY-R030.4.11")
@pytest.mark.parametrize("program", ["arbora-terminal", "arbora-desktop"])
def test_a_program_of_a_person_counts_where_arbora_declares_its_client(
    monkeypatch: pytest.MonkeyPatch,
    program: str,
) -> None:
    """Elsewhere nobody keeps password grants away from it, so the operator names it."""
    monkeypatch.delenv("ARBORA_IDENTITY_CLIENT_CONTRACT", raising=False)
    assert program not in person_clients(RuntimeConfig())
    monkeypatch.setenv("ARBORA_IDENTITY_CLIENT_CONTRACT", '{"realm": "one"}')
    assert program in person_clients(RuntimeConfig())


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize("name", ["", "arbora-process", "arbora-broker"])
def test_a_client_of_arbora_itself_stops_the_start(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    login = {"client_id": "arbora-process", "client_secret_ref": "env://UNUSED"}
    monkeypatch.setenv("KG_IDENTITY_OAUTH2", json.dumps(login))
    monkeypatch.setenv("IDENTITY_BROKER_CLIENT_ID", "arbora-broker")
    check_person_clients(RuntimeConfig())
    monkeypatch.setenv("AUTH_PERSON_CLIENTS", json.dumps([TERMINAL, name]))
    with pytest.raises(ValueError, match="AUTH_PERSON_CLIENTS"):
        check_person_clients(RuntimeConfig())


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize("op_id", sorted(PERSON_ASKS))
def test_a_run_under_the_persons_login_starts_no_other_one(
    monkeypatch: pytest.MonkeyPatch, op_id: str
) -> None:
    with RunOriginRegistry().agent_run_origin_scope(session(), "web", "run"):
        assert _answer(monkeypatch, op_id, {})[0].code == "CONFIRMATION_REQUIRED"


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize(
    ("op_id", "cause", "code"),
    [
        ("agents.run", None, "CONFIRMATION_REQUIRED"),
        ("agents.run", "another", "CONFIRMATION_REQUIRED"),
        ("agents.run", "unreadable", "UNAVAILABLE"),
        ("agents.goals.run", "uncalibrated", "CONFIRMATION_REQUIRED"),
        ("memory.delete", "uncalibrated", "CONFIRMATION_REQUIRED"),
        ("memory.files.save", "uncalibrated", "CONFIRMATION_REQUIRED"),
    ],
)
def test_only_this_hold_of_these_operations_is_lifted(
    monkeypatch: pytest.MonkeyPatch, op_id: str, cause: str | None, code: str
) -> None:
    assert _answer(monkeypatch, op_id, {}, cause=cause)[0].code == code


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({}, "OK"),  # the operation's own default is the person's memory
        ({"scope": "principal"}, "OK"),
        ({"scope": "shared"}, "CONFIRMATION_REQUIRED"),
    ],
)
def test_only_the_persons_own_memory_counts(
    monkeypatch: pytest.MonkeyPatch, params: dict[str, Any], code: str
) -> None:
    assert _answer(monkeypatch, "memory.write", {}, params=params)[0].code == code


# spec: ARBORA-OPS-R867.11
def test_a_memory_entry_without_a_scope_does_not_count() -> None:
    asked = with_own_client(
        "memory.write", {}, made_caller(**PERSON), nested=False, clients=CLIENTS
    )
    assert person_asked("memory.write", OWN, asked)
    assert not person_asked("memory.write", {}, asked)


# spec: ARBORA-OPS-R867.11
def _fields(name: str) -> Any:
    op = get_registry().get(name)
    assert op is not None and op.params is not None
    return op.params.model_fields


def test_the_target_is_never_a_choice_of_the_request() -> None:
    """The engine takes the owner from the verified identity; no argument names one."""
    assert set(_fields("preferences.set")) == {
        "value",
        "expected_version",
    }
    entry = _fields("memory.write")
    assert set(entry) == {
        "key",
        "namespace",
        "scope",
        "value",
        "expected_version",
        "content_origin",
        "expires_in_s",
    }
    assert entry["scope"].default == "principal"


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize("op_id", sorted(PERSON_ASKS))
def test_an_inner_call_is_not_the_persons_own(op_id: str) -> None:
    asked = with_own_client(
        op_id, OWN, made_caller(**PERSON), nested=True, clients=CLIENTS
    )
    assert not person_asked(op_id, OWN, asked)
    assert asked.own_request is False


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize("op_id", sorted(PERSON_ASKS))
def test_it_opens_no_approval(op_id: str) -> None:
    """The word that lifts the hold is no approval client and no own request."""
    asked = with_own_client(
        op_id, OWN, made_caller(**PERSON), nested=False, clients=CLIENTS
    )
    assert (asked.own_request, asked.client, asked.admission) == (False, "", "")
    services, *_ = setup_services()
    toggle = "fleet.tools.toggle"
    person = with_own_client(
        toggle, {}, made_caller(**PERSON), nested=False, clients=CLIENTS
    )
    assert person.by_person is False
    refusal = attended_refusal(toggle, {}, person, services.config)
    assert refusal is not None
    assert refusal.details["reason"] == "approval_client_unknown"


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize(
    ("admission", "own", "counts"),
    [
        ("page", True, True),
        ("secret", True, True),
        # What came in over the MCP door says nothing about the page or the secret.
        ("", True, False),
        ("page", False, False),
    ],
)
def test_without_sign_in_the_local_page_and_its_secret_stand_for_the_person(
    admission: str, own: bool, counts: bool
) -> None:
    known = made_caller()
    facts = {
        each.name: getattr(known, each.name)
        for each in fields(AnonymousCaller)
        if each.init
    }
    facts = {**facts, "own_request": own, "admission": admission}
    asked = with_own_client(
        "agents.run", {}, AnonymousCaller(**facts), nested=False, clients=CLIENTS
    )
    assert person_asked("agents.run", {}, asked) is counts


# spec: ARBORA-OPS-R867.11
def test_a_session_in_use_does_not_make_a_call_the_persons_own() -> None:
    with use_session(session()):
        asked = with_own_client(
            "agents.run",
            {},
            made_caller(**{**PERSON, "own_request": False}),
            nested=False,
            clients=CLIENTS,
        )
    assert not person_asked("agents.run", {}, asked)


# spec: ARBORA-OPS-R867.11
@pytest.mark.parametrize("inner", ["fleet.call", "memory.write", "agents.run"])
def test_a_changing_tool_in_the_run_that_a_person_started_waits(inner: str) -> None:
    """The run was started without a preview; what it changes still asks the person."""

    async def cold(*_: Any) -> str:
        return Verdict("require_confirmation", "uncalibrated")

    async def writes(*_: Any) -> Any:
        return fleet_decision(effect=Effect.WRITE)

    ran: list[str] = []
    person = made_caller(**PERSON)
    services, runtime, audit, *_ = setup_services(
        registry=Registry(
            [
                operation(id="agents.run"),
                operation(id="fleet.call"),
                operation(id="memory.write", params=_Entry),
            ]
        ),
        external_effect_operations=frozenset({"agents.run", "fleet.call"}),
        autonomy=cold,
        fleet_effect=writes,
    )

    async def the_run() -> dict[str, Any]:
        ran.append("started")
        # A tool of the run that comes back over a door with the person's own token.
        with RunOriginRegistry().agent_run_origin_scope(session(), "web", "run"):
            answer = await invoke(
                inner,
                {},
                person,
                Surface.MCP,
                services=services,
                idempotency_key="two",
            )
        ran.append(answer.code)
        return {"value": 1}

    runtime.on_dispatch = the_run
    outer = run(services, supplied=person, op_id="agents.run", idempotency_key="one")
    assert outer.code == "OK"
    assert ran == ["started", "CONFIRMATION_REQUIRED"]


# spec: ARBORA-OPS-R867.11
# spec: ARBORA-OPS-R918.2
@pytest.mark.parametrize("op_id", sorted(PERSON_ASKS))
def test_an_operators_rule_counts_also_for_what_a_person_asked_for(
    monkeypatch: pytest.MonkeyPatch, op_id: str
) -> None:
    """A rule that asks somebody is never skipped; a stop alone waits for nobody."""
    answer, _events = _answer(monkeypatch, op_id, {}, rule=engine_gate)
    if op_id in {"agents.autonomy.stop", "agents.tasks.cancel"}:
        assert answer.code == "OK"
        return
    assert answer.code == "CONFIRMATION_REQUIRED"
    assert answer.details["cause"] == "stored_rule"


# spec: ARBORA-OPS-R918.2
@pytest.mark.parametrize(
    "facts",
    [
        {},
        {"principal_kind": "service"},
        {"delegated": True},
        {"own_request": False},
    ],
    ids=["a person", "a service", "a delegated agent", "a step of a run or a program"],
)
def test_an_operators_rule_holds_whoever_asks(
    monkeypatch: pytest.MonkeyPatch, facts: dict[str, Any]
) -> None:
    """The engine allows the action, and still the rule asks first."""
    free, _events = _answer(monkeypatch, "notes.keep", facts, cause="allow")
    assert free.code == "OK"
    answer, _events = _answer(
        monkeypatch, "notes.keep", facts, cause="allow", rule=engine_gate
    )
    assert answer.code == "CONFIRMATION_REQUIRED"
    assert answer.details["cause"] == "stored_rule"


# spec: ARBORA-OPS-R918.2
def test_an_unreadable_rule_is_not_the_absence_of_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def lost(_op_id: str, _tenant: str) -> Any:
        raise RuntimeError("no answer")

    answer, _events = _answer(monkeypatch, "preferences.set", {}, rule=lost)
    assert answer.code == "UNAVAILABLE"
