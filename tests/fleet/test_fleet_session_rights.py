"""The fleet's own check uses the rights that the door decided (ARBORA-FLEET-R021.3).

Each caller here goes the way of a request: the claims of a verified token, the person's
present rights in the directory, then the session.
"""

from __future__ import annotations

import asyncio
from contextlib import AbstractContextManager
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp.exceptions import ToolError

from arbora.api.invoke.eg_audit import _outcome_status
from arbora.api.invoke.raised_refusals import settled_refusal
from arbora.core.settings import RuntimeConfig
from arbora.fleet.fleet_capabilities import FleetRightMissing, require_fleet_capability
from arbora.fleet.proxied_calls import ProxiedCalls
from arbora.security.request_identity import actor_from_claims, mint_graph_session
from arbora.security.session import GraphSession, use_session
from tests.security.test_people import Engine, _claims, _people

pytestmark = pytest.mark.spec("ARBORA-FLEET-R021.3")

CONFIG = RuntimeConfig()
CONFIG.auth_jwt_audience = "arbora"
CONFIG.kg_policy_version = "1"
FAR = 4_000_000_000
RIGHTS = ("kg:read", "kv:write", "mcp:delegate", "mcp:discover")
DELEGATED = {"act": {"sub": "agent:helper"}}


def _session(held: tuple[str, ...] = RIGHTS, **token: Any) -> GraphSession:
    """The session of one request of a person who holds ``held`` in the store."""
    engine = Engine()
    engine.links["subject-1"] = "usr:1"
    engine.scopes["usr:1"] = held
    claims = _claims(exp=FAR, **token)
    actor = actor_from_claims(claims, CONFIG)
    named = asyncio.run(_people(engine).name(actor, claims))
    return mint_graph_session(named, CONFIG)


def _raw_token(monkeypatch: pytest.MonkeyPatch, *scopes: str) -> None:
    """A request whose token states ``scopes``; the check must not look at them."""
    where = "fastmcp.server.dependencies"
    monkeypatch.setattr(f"{where}.get_http_request", SimpleNamespace)
    monkeypatch.setattr(
        f"{where}.get_access_token",
        lambda: SimpleNamespace(scopes=list(scopes), claims={}),
    )


@pytest.mark.parametrize("kind", ["discover", "delegate"])
@pytest.mark.parametrize(
    "token",
    [
        pytest.param({}, id="the token says nothing about rights"),
        pytest.param({"scope": "openid profile"}, id="only names of the provider"),
        pytest.param({"scope": "mcp:discover mcp:delegate"}, id="the token names both"),
        pytest.param({"azp": "phone"}, id="another client that names no rights"),
        pytest.param(
            {**DELEGATED, "scope": "mcp:discover mcp:delegate"},
            id="a delegated token that names both",
        ),
    ],
)
def test_the_rights_of_the_store_count(
    monkeypatch: pytest.MonkeyPatch, kind: str, token: dict[str, Any]
) -> None:
    _raw_token(monkeypatch)
    with use_session(_session(**token)):
        require_fleet_capability(kind)


@pytest.mark.parametrize("kind", ["discover", "delegate"])
@pytest.mark.parametrize(
    "token",
    [
        pytest.param({"scope": "kg:read"}, id="a client with fewer rights"),
        pytest.param({"roles": ["kg:read"]}, id="a cut stated as roles"),
        pytest.param({"scope": "mcp:delegat"}, id="a misspelled right"),
        pytest.param({"azp": "phone", "scope": "kg:read"}, id="another client, cut"),
        pytest.param({**DELEGATED, "scope": "kg:read"}, id="a delegated token, cut"),
        pytest.param(
            {"iss": "arbora", "delegation": ["usr:1", "agent:x"], "scope": "kg:read"},
            id="a grant that arbora made for an agent",
        ),
    ],
)
def test_the_same_person_through_a_cut_token_is_refused(
    monkeypatch: pytest.MonkeyPatch, kind: str, token: dict[str, Any]
) -> None:
    _raw_token(monkeypatch, "mcp:discover", "mcp:delegate")
    with use_session(_grant_or_person(token)), pytest.raises(FleetRightMissing) as no:
        require_fleet_capability(kind)
    assert no.value.missing == (f"mcp:{kind}",)
    assert "Nothing was sent" in str(no.value)


def _grant_or_person(token: dict[str, Any]) -> GraphSession:
    """A token of arbora's own names an id of the directory and keeps what it states."""
    if token.get("iss") != "arbora":
        return _session(**token)
    claims = _claims(**{**token, "exp": FAR, "sub": "usr:1", "roles": []})
    return mint_graph_session(actor_from_claims(claims, CONFIG), CONFIG)


@pytest.mark.parametrize("kind", ["discover", "delegate"])
def test_a_token_gives_no_right_that_the_store_does_not(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    _raw_token(monkeypatch, "mcp:discover", "mcp:delegate")
    session = _session(("kg:read",), scope="kg:read mcp:discover mcp:delegate")
    with use_session(session), pytest.raises(FleetRightMissing):
        require_fleet_capability(kind)


def test_a_request_without_a_session_has_no_rights(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _raw_token(monkeypatch, "mcp:discover", "mcp:delegate")
    with pytest.raises(ToolError, match="Verified caller session required"):
        require_fleet_capability("delegate")


def test_a_right_of_the_connector_itself_is_named() -> None:
    with use_session(_session()), pytest.raises(FleetRightMissing) as no:
        require_fleet_capability("delegate", ["finance:read"])
    refusal = settled_refusal(ExceptionGroup("calls", [no.value]))
    assert refusal is not None
    assert refusal.code == "SCOPE_REQUIRED"
    assert refusal.details == {"missing_scopes": ["finance:read"]}
    assert _outcome_status(refusal.code) == "denied"  # what the audit entry says


class _Calls(ProxiedCalls):
    """The one governed call, with nothing behind it."""

    def __init__(self, refused: Exception) -> None:
        self._refused = refused
        self.load_catalog: Any = dict

    async def _send_admitted_child_once(self, *_args: Any, **_options: Any) -> Any:
        raise self._refused


def _gate(monkeypatch: pytest.MonkeyPatch) -> AbstractContextManager[Any]:
    monkeypatch.setattr("arbora.fleet.proxied_calls._gate_state", lambda *_: "send")
    return use_session(_session())


def test_whatever_stops_a_call_before_it_is_sent_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _gate(monkeypatch):
        calls = _Calls(ToolError("Invalid call timeout"))
        result = asyncio.run(calls.call_admitted_child_once("desk", "read"))
        assert result.structured_content["error"] == {
            "code": "UNAVAILABLE",
            "message": "nothing was sent; call could not be made: Invalid call timeout",
        }
        calls = _Calls(FleetRightMissing("needed", ["mcp:delegate"]))
        with pytest.raises(FleetRightMissing):
            asyncio.run(calls.call_admitted_child_once("desk", "read"))
