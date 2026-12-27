"""A run never counts as the person it works for (ARBORA-OPS-R918.80)."""

from __future__ import annotations

import ast
import asyncio
import dataclasses
import time
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from joserfc import jwt

import arbora
from arbora.a2a.run_delegation import ResolvedRunDelegation
from arbora.a2a.run_session import owner_session, working_session
from arbora.access.bypass_approvals import _own_session
from arbora.api.mcp.caller import VerifiedMCPCaller
from arbora.api.ops.approvals import _in_person
from arbora.core.settings import RuntimeConfig
from arbora.fleet.actor_exchange import claims_for_actor
from arbora.identity.issuer import IssuerSettings, LocalIssuer
from arbora.security import request_identity
from arbora.security.actor_context import ActorContext, SessionUse
from arbora.security.forward_credential import (
    ForwardRefused,
    mint_forward_credential,
    process_signing_key,
)
from arbora.security.key_cache import JwksCache
from arbora.security.own_process import RUN_CLAIM, own_process
from arbora.security.run_tool_subset import bind_run_tool_subset
from tests.a2a.test_operation_bridge import session
from tests.api.test_run_requests import _Host
from tests.security.test_own_credential_at_the_door import (
    CLIENT,
    DOORS,
    _bearer,
    _named_addresses,
    _token,
    keys,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.80")
__all__ = ["_named_addresses", "keys"]

#: Tokens with which a run can come back through a door.
OF_A_RUN: dict[str, dict[str, Any]] = {
    "an acting party": {"act": {"sub": "agent:helper"}},
    "an empty acting party": {"act": {}},
    "a chain of delegation": {"delegation": ["person:one", "agent:helper"]},
    "arbora's mark": {RUN_CLAIM: True},
    "arbora's mark with no": {RUN_CLAIM: False},
    "exchanged by arbora": {"azp": CLIENT, "client_id": None},
    "exchanged by arbora, older form": {"client_id": CLIENT},
}


def _uses(monkeypatch: pytest.MonkeyPatch) -> list[SessionUse]:
    """What each actor says that a door makes, in order."""
    seen: list[SessionUse] = []
    made = request_identity.actor_from_claims_and_group_map

    def watched(*args: Any, **facts: Any) -> Any:
        actor = made(*args, **facts)
        seen.append(actor.used_by)
        return actor

    monkeypatch.setattr(request_identity, "actor_from_claims_and_group_map", watched)
    return seen


#: These only verify the token; what comes after them makes the actor.
_VERIFIES_ONLY = {"mcp", "boundary", "operations"}


@pytest.mark.parametrize("door", sorted(set(DOORS) - _VERIFIES_ONLY))
@pytest.mark.parametrize("token", OF_A_RUN)
def test_a_token_of_a_run_opens_no_request_at_any_door(
    keys: JwksCache, door: str, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _uses(monkeypatch)
    asyncio.run(DOORS[door](keys, _bearer(_token(email="p@example.test"))))
    assert seen and set(seen) == {SessionUse.REQUEST}
    seen.clear()
    marked = _token(email="p@example.test", **OF_A_RUN[token])
    asyncio.run(DOORS[door](keys, _bearer(marked)))
    assert seen and set(seen) == {SessionUse.RUN}


@pytest.mark.parametrize("token", OF_A_RUN)
def test_the_mcp_door_makes_its_caller_from_the_same_claims(
    keys: JwksCache, token: str
) -> None:
    """The verifier of that door hands over claims; its middleware makes the actor."""
    from arbora.security.request_identity import actor_from_claims

    claims = {
        "sub": "person:one",
        "tenant_id": "tenant:one",
        "email": "p@example.test",
        "azp": "web",
        "exp": int(time.time()) + 300,
    }
    person = actor_from_claims(claims, keys.config)
    run = actor_from_claims({**claims, **OF_A_RUN[token]}, keys.config)
    assert (person.used_by, run.used_by) == (SessionUse.REQUEST, SessionUse.RUN)
    assert _asks_itself(
        session().with_actor(replace(session().actor, used_by=person.used_by))
    )
    assert not _asks_itself(
        session().with_actor(replace(session().actor, used_by=run.used_by))
    )


def _asks_itself(bound: Any) -> bool:
    """What the MCP door says of its caller, outside the task of any run."""
    door = VerifiedMCPCaller(
        session_for_request=lambda: bound, credential_kind_for_request=lambda: "bearer"
    )
    caller = door.caller_for_request()
    assert caller is not None
    return caller.own_request


def test_a_credential_that_arbora_signs_for_a_run_says_so() -> None:
    person = session().actor

    def marked(actor: Any) -> Any:
        token = mint_forward_credential(actor, "server-a", "signed_assertion").token
        return jwt.decode(token, process_signing_key()).claims.get(RUN_CLAIM)

    assert marked(person) is None
    assert marked(replace(person, used_by=SessionUse.RUN)) is True
    assert marked(replace(person, used_by=SessionUse.UNKNOWN)) is True
    with bind_run_tool_subset((), "item:1"):
        assert marked(person) is True


async def test_a_connector_token_that_arbora_issues_for_a_run_says_so() -> None:
    """The issuer of arbora's own sign-in makes these, and a connector may bring one back."""
    signed: list[Mapping[str, Any]] = []

    class _Issuer(LocalIssuer):
        def __init__(self) -> None:
            self._settings = IssuerSettings("https://arbora.example", "own-door", "t")
            self._clock = time.time

        def _sign(self, claims: Mapping[str, Any]) -> str:
            signed.append(claims)
            return "token"

    person = replace(session().actor, credential_expires_at=int(time.time()) + 600)
    for used_by in (SessionUse.REQUEST, SessionUse.RUN, SessionUse.TAKEN_UP):
        claims = claims_for_actor(replace(person, used_by=used_by))
        assert claims is not None
        await _Issuer().exchange(claims, "connector-a")
    own = own_process(RuntimeConfig())
    assert [own.use_of(claims) for claims in signed] == [
        SessionUse.REQUEST,
        SessionUse.RUN,
        SessionUse.RUN,
    ]


@pytest.mark.parametrize(
    "name", ["AUTH_JWT_AUDIENCE", "FASTMCP_SERVER_AUTH_JWT_AUDIENCE"]
)
def test_no_credential_is_made_for_a_door_of_arbora(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(name, "own-door")
    with pytest.raises(ForwardRefused, match="FORWARD_EXCHANGE_REFUSED"):
        mint_forward_credential(
            session().actor,
            "own-door",
            "token_exchange",
            exchange=lambda _audience: "token",
            config=RuntimeConfig(),
        )


SCOPES = frozenset({"example:write"})


async def _rights(_person: str) -> frozenset[str]:
    return SCOPES


def _working(given: Any) -> Any:
    ends = int(time.time()) + 600
    return working_session(given, run_id="run:1", ends_at=ends, rights_of=_rights)


def _taken_up() -> Any:
    """The session of a run after a hard stop, made from what the engine stored."""
    ends = int(time.time()) + 600
    stored = ResolvedRunDelegation(
        "a2a-run:1", "person:one", tuple(SCOPES), ends * 1000
    )
    person = SimpleNamespace(scopes=SCOPES, roles=(), groups=())
    return owner_session(
        session(), stored, person, run_id="run:1", ends_at=ends, rights_of=_rights
    )


def _delegated() -> Any:
    given = session()
    return given.with_actor(replace(given.actor, delegated=True))


#: Each session of a run, and whether arbora took the run up again.
RUNS: dict[str, tuple[Any, bool]] = {
    "a run": (lambda: _working(session()), False),
    "an agent that a run started": (lambda: _working(_working(session())), False),
    "a run of a delegated token": (lambda: _working(_delegated()), False),
    "a run taken up again": (_taken_up, True),
    "an agent of a run taken up again": (lambda: _working(_taken_up()), True),
}


@pytest.mark.parametrize("which", RUNS)
async def test_no_run_confirms_or_approves_as_its_person(which: str) -> None:
    """Also where nothing of the running task says that a run acts."""
    make, taken_up = RUNS[which]
    bound = make()
    assert not _asks_itself(bound)
    who = _caller(bound)
    assert not _in_person(who)
    host = _Host()  # its engine wants a person's word for every write

    async def confirmed(caller: Any, name: str) -> str:
        shown = await host.call(name=name, require_plan=True, who=caller)
        assert shown.code == "CONFIRMATION_REQUIRED"
        sent = {"plan_ref": shown.details["plan_ref"], "require_plan": True}
        return str((await host.call(name=name, who=caller, **sent)).code)

    assert await confirmed(who, "run") != "OK"
    assert not host.runtime.calls
    assert await confirmed(_caller(session()), "person") == "OK"
    assert bound.actor.used_by == ("taken_up" if taken_up else "run")
    assert bound.actor.delegated is (taken_up or "delegated" in which)


def _caller(bound: Any) -> Any:
    from arbora.api.mcp.caller import caller_from_session

    return caller_from_session(bound, credential_kind="bearer")


@pytest.mark.parametrize("which", RUNS)
def test_the_bypass_covers_a_run_only_until_it_is_taken_up(which: str) -> None:
    make, taken_up = RUNS[which]
    bound = make()
    named = bound.with_actor(replace(bound.actor, asked_through="editor"))
    switch: Any = SimpleNamespace(tenant="tenant:one", clients=("editor",))
    assert _own_session(named, switch) is not (taken_up or bound.actor.delegated)


def _calls(root: Path) -> Iterator[tuple[str, ast.Call]]:
    """Each call in arbora that names who uses a session, or makes an actor."""
    for path in root.rglob("*.py"):
        text = path.read_text()
        if "ActorContext(" in text or "SessionUse.REQUEST" in text:
            name = str(path.relative_to(root))
            nodes = ast.walk(ast.parse(text))
            yield from ((name, node) for node in nodes if isinstance(node, ast.Call))


def _said(call: ast.Call) -> str:
    """What ``call`` says about who uses the session, or empty."""
    return next((ast.unparse(k.value) for k in call.keywords if k.arg == "used_by"), "")


def test_every_place_that_makes_an_actor_says_who_uses_it() -> None:
    """The field has no default, and only a door or arbora's own process says "request"."""
    [field] = [f for f in dataclasses.fields(ActorContext) if f.name == "used_by"]
    assert field.default is field.default_factory is dataclasses.MISSING
    calls = list(_calls(Path(arbora.__file__).parent))
    makes = [(n, c) for n, c in calls if ast.unparse(c.func) == "ActorContext"]
    assert makes and [f"{n}:{c.lineno}" for n, c in makes if not _said(c)] == []
    assert {n for n, c in calls if _said(c) == "SessionUse.REQUEST"} == {
        "identity/browser_runtime.py",  # the page's own sign-in
        # A message of the account that a person connected. It names no client, so it is
        # never the person's own word for an approval.
        "mcp_server/chat_door.py",
        "security/anonymous.py",  # the one local person
        "security/request_identity.py",  # a signed delivery of a code host
        "security/system_session.py",  # arbora's own process
    }
