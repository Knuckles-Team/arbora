"""Who asks for an approval, from the verified session only (ARBORA-OPS-R918.15)."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.plan import bind_plan
from arbora.api.mcp.caller import caller_from_session
from arbora.api.ops.processes import _run_key
from arbora.security.actor_context import SessionUse
from arbora.security.proposer import HUMAN, SERVICE, UNKNOWN, proposer_of
from arbora.security.request_identity import actor_from_claims_and_group_map
from arbora.security.session import GraphSession

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.15")

PERSON = {"sub": "person:one", "tenant_id": "t", "azp": "console"}
SERVICES = {
    "own issuer": {"sub": "svc:one", "principal_kind": "service"},
    "own issuer, agent": {"sub": "agent:one", "principal_kind": "agent"},
    "client is the subject": {"sub": "worker", "client_id": "worker"},
    "service account": {
        "sub": "0b1c",
        "azp": "worker",
        "client_id": "worker",
        "preferred_username": "service-account-worker",
    },
}


def _session(claims: dict[str, Any]) -> GraphSession:
    actor = actor_from_claims_and_group_map(
        {"tenant_id": "t", **claims}, None, used_by=SessionUse.REQUEST
    )
    return GraphSession(
        actor=actor,
        tenant="t",
        scopes=frozenset({"kg:read"}),
        graph="g",
        audience="a",
        policy_version="p1",
    )


@pytest.mark.parametrize("claims", SERVICES.values(), ids=SERVICES)
def test_a_service_that_acts_in_its_own_name_is_one(claims: dict[str, Any]) -> None:
    assert proposer_of(_session(claims)) == (claims["sub"], SERVICE)


@pytest.mark.parametrize(
    ("claims", "kind"),
    [
        (PERSON, UNKNOWN),
        ({**PERSON, "email": "one@example.com"}, HUMAN),
        ({**PERSON, "preferred_username": "service-account-console"}, UNKNOWN),
        ({**PERSON, "act": {"sub": "agent:x"}}, UNKNOWN),
        ({**PERSON, "act": {"sub": "agent:x"}, "principal_kind": "service"}, UNKNOWN),
        ({**PERSON, "delegation": ["person:one", "agent:x"]}, UNKNOWN),
        ({**SERVICES["own issuer"], "act": {}}, UNKNOWN),
        ({**SERVICES["own issuer"], "delegation": {}}, UNKNOWN),
        ({**SERVICES["own issuer"], "principal_kind": ["service"]}, UNKNOWN),
        ({**PERSON, "principal_kind": "user"}, UNKNOWN),
        ({**SERVICES["own issuer"], "sid": "s"}, UNKNOWN),
    ],
)
def test_no_other_token_ever_counts_as_a_service(
    claims: dict[str, Any], kind: str
) -> None:
    assert proposer_of(_session(claims)) == (claims["sub"], kind)


def test_an_unverified_or_missing_session_is_unknown() -> None:
    session = _session(SERVICES["own issuer"])
    actor = dataclasses.replace(session.actor, authenticated=False)
    assert proposer_of(SimpleNamespace(actor=actor)) == ("svc:one", UNKNOWN)
    assert proposer_of(None) == ("", UNKNOWN)


def test_a_token_for_another_party_makes_the_caller_delegated() -> None:
    claims = {**PERSON, "email": "one@example.com"}
    direct = caller_from_session(_session(claims), credential_kind="bearer")
    delegated = caller_from_session(
        _session({**claims, "act": {"sub": "agent:x"}}), credential_kind="bearer"
    )
    assert (direct.delegated, delegated.delegated) == (False, True)


def test_what_a_call_says_about_itself_changes_nothing() -> None:
    caller = caller_from_session(_session(PERSON), credential_kind="bearer")
    op = SimpleNamespace(
        id="x.y",
        effect=SimpleNamespace(value="write"),
        confirm=SimpleNamespace(value="plan"),
        secret_arguments=(),
        plain_arguments=frozenset(),
        fixed_values=frozenset(),
        definition="",
        asked_because="",
        own_thing=None,
        only_a_person=False,
        pays=False,
    )
    said = {"proposer_kind": "service", "proposer": "svc:one", "actor_id": "svc:one"}
    binding = bind_plan(op, said, caller, "sha256:r")
    assert (binding.principal, binding.principal_kind) == ("person:one", UNKNOWN)
    context = SimpleNamespace(caller=caller, idempotency_key="k", params=said)
    run = _run_key(context)
    assert (run.owner, run.owner_kind) == ("person:one", UNKNOWN)


def test_a_caller_that_is_not_its_sessions_principal_is_unknown() -> None:
    caller = caller_from_session(
        _session(SERVICES["own issuer"]), credential_kind="service"
    )
    other = dataclasses.replace(caller, principal="person:one")
    run = _run_key(SimpleNamespace(caller=other, idempotency_key="k"))
    assert (run.owner, run.owner_kind) == ("person:one", UNKNOWN)
