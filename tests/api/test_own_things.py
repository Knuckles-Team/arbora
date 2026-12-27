"""What a person removes of their own, they confirm themselves (ARBORA-OPS-R918.81)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from arbora.api.invoke import invoke
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import chat_links, identity_mfa
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, OwnThing, Surface
from arbora.run_origin import agent_run
from tests.api.test_invoke_contract import caller, operation, setup_services

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.81")
WEB = "web"
OP = "sample.remove"
_RULE = {
    "gate_class": "production_qa",
    "approver_roles": ["operator"],
    "expires_in_ms": 600_000,
    "origin": "default",
}
#: Every operation that a person confirms for themselves, and how.
OWN = {
    "chats.delete": OwnThing.CONFIRMED,
    "identity.self.mfa.credentials.remove": OwnThing.FRESH_FACTOR,
    "memories.delete": OwnThing.CONFIRMED,
    "messaging.links.remove": OwnThing.CONFIRMED,
    "schedules.delete": OwnThing.CONFIRMED,
}


@pytest.fixture(autouse=True)
def _our_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", WEB)


class _Thing(BaseModel):
    thing: str
    value: int = 1


class _Host:
    """The real pipeline and plan store; the stored rule names an operator."""

    def __init__(self, own: OwnThing | None, **rule: Any) -> None:
        async def reader(_op: str, _tenant: str) -> dict[str, Any]:
            return {**_RULE, **rule}

        op = operation(id=OP, effect=Effect.DESTRUCTIVE, params=_Thing, own_thing=own)
        built = setup_services(op, gate_reader=reader)
        self.services, *_, self.leases = built
        self.leases.auto_approve = False

    async def send(self, plan_ref: str | None = None, **who: Any) -> Any:
        """The person sends the call, or its plan, from the web page."""
        page = {"principal_kind": "human", "own_request": True, "client": WEB}
        return await invoke(
            OP,
            {"thing": "a"},
            caller(**{**page, **who}),
            Surface.HTTP,
            services=self.services,
            idempotency_key="key-a",
            plan_ref=plan_ref,
        )

    async def confirmed(self, **who: Any) -> Any:
        shown = await self.send()
        assert shown.code == "CONFIRMATION_REQUIRED"
        return await self.send(shown.details["plan_ref"], **who)


def _ago(seconds: float | None) -> int | None:
    return None if seconds is None else int((time.time() - seconds) * 1000)


async def test_a_person_without_a_role_removes_what_is_theirs() -> None:
    assert (await _Host(OwnThing.CONFIRMED).confirmed()).code == "OK"


@pytest.mark.parametrize(
    ("own", "rule"),
    [
        (None, {}),  # another person's thing, or one that can be
        (OwnThing.CONFIRMED, {"origin": "operator"}),
        (OwnThing.CONFIRMED, {"two_person": True}),
    ],
)
async def test_everything_else_keeps_its_approver(own: Any, rule: Any) -> None:
    refused = await _Host(own, **rule).confirmed()
    assert refused.code == "APPROVAL_REQUIRED"


@pytest.mark.parametrize(
    "who",
    [
        {"own_request": False},
        {"client": "another-program"},
        {"delegated": True},
        {"principal_kind": "service"},
    ],
)
async def test_only_the_person_themselves_confirms(who: dict[str, Any]) -> None:
    refused = await _Host(OwnThing.CONFIRMED).confirmed(**who)
    assert refused.code != "OK"


async def test_a_run_never_confirms_what_it_wants_to_remove() -> None:
    host = _Host(OwnThing.CONFIRMED)
    shown = await host.send()
    with agent_run():
        refused = await host.send(shown.details["plan_ref"])
    assert refused.code != "OK"


@pytest.mark.parametrize(
    ("age_s", "code"),
    [
        (5, "OK"),
        (None, "APPROVAL_REQUIRED"),
        (3600, "APPROVAL_REQUIRED"),
        (-3600, "APPROVAL_REQUIRED"),
    ],
)
async def test_a_sign_in_method_needs_a_fresh_second_factor_or_an_operator(
    age_s: int | None, code: str
) -> None:
    host = _Host(OwnThing.FRESH_FACTOR)
    answer = await host.confirmed(mfa_at_ms=_ago(age_s))
    assert answer.code == code
    if code != "OK":
        assert "second factor" in answer.details["next_step"]
        assert answer.details["approver_roles"] == ["operator"]


def test_the_class_and_not_the_name_says_what_is_ones_own() -> None:
    # The second factors have no route yet; their class is ready.
    served = [*get_registry(), *identity_mfa.operations()]
    found = {op.id: op.own_thing for op in served if op.own_thing}
    assert found == OWN


@pytest.mark.parametrize("field", ["user_id", "principal", "everybody", "owner"])
def test_no_argument_of_such_an_operation_names_a_person(field: str) -> None:
    params = type("P", (BaseModel,), {"__annotations__": {field: str}})
    own = {"own_thing": OwnThing.CONFIRMED}
    with pytest.raises(ValidationError, match="names a person"):
        operation(id=OP, effect=Effect.DESTRUCTIVE, params=params, **own)
    with pytest.raises(ValidationError, match="names a person"):
        operation(id=OP, effect=Effect.WRITE, params=_Thing, **own)


class _Links:
    """One link of ``ann`` in the tenant ``t``."""

    def __init__(self) -> None:
        self.ended: list[str] = []

    async def named(self, link_id: str) -> Any:
        known = {"l-1": SimpleNamespace(tenant="t", principal="usr:ann")}
        return known.get(link_id)

    async def end(self, link_id: str) -> bool:
        self.ended.append(link_id)
        return True


@pytest.mark.spec("ARBORA-MESSAGING-R007.3")
@pytest.mark.parametrize(
    ("handler", "person", "tenant", "ends"),
    [
        ("handle_remove", "usr:ann", "t", True),
        ("handle_remove", "usr:bob", "t", False),
        ("handle_remove", "usr:ann", "other", False),
        ("handle_revoke", "usr:bob", "t", True),
        ("handle_revoke", "usr:bob", "other", False),
    ],
)
async def test_a_link_of_somebody_else_is_ended_by_an_administrator_alone(
    monkeypatch: pytest.MonkeyPatch,
    handler: str,
    person: str,
    tenant: str,
    ends: bool,
) -> None:
    """Who administers has no more rights over the operation for one's own."""
    from contextlib import nullcontext

    links = _Links()
    chats = SimpleNamespace(links=links, as_process=nullcontext)
    monkeypatch.setattr(chat_links, "_chats", lambda: chats)
    session = SimpleNamespace(actor=SimpleNamespace(person_id=person))
    who = {"tenant": tenant, "session": session}
    who["effective_scopes"] = frozenset({"identity:admin", "identity:self"})
    context = SimpleNamespace(caller=SimpleNamespace(**who))
    call = getattr(chat_links, handler)(context, {"link_id": "l-1"}, None)
    if ends:
        assert (await call)["removed"] is True
    else:
        with pytest.raises(OperationRefused, match="NOT_FOUND"):
            await call
    assert links.ended == ["l-1"] * ends
