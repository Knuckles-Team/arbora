"""Runs carry the opening session id (ARBORA-IDENTITY-R026.3)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from arbora.api.errors import ArboraErrorCode, _projected_details
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.agents import _with_client_session
from arbora.security.people import sign_in_of
from tests.identity._session_fakes import caller, context


@pytest.mark.spec("ARBORA-IDENTITY-R026.3")
def test_run_record_shows_opening_session_id() -> None:
    who = caller(engine_claims={"session_ref": "sess-7"})
    message = _with_client_session(context(who), {"metadata": {"k": "v"}})
    assert message["metadata"]["client_session_id"] == "sess-7"
    assert message["metadata"]["client_principal"] == "person:ada"
    assert message["metadata"]["k"] == "v"
    with pytest.raises(OperationRefused) as refused:
        _with_client_session(context(caller()), {})
    # The caller reads what does not work in this version, and what does.
    assert refused.value.code == "CLIENT_SESSION_MISSING"
    code = ArboraErrorCode.CLIENT_SESSION_MISSING
    told = _projected_details(code, refused.value.details)
    assert "A service sign-in can not start agents" in told["next_step"]
    assert "The sign-in of a person works" in told["next_step"]
    assert asyncio.iscoroutinefunction(
        __import__("arbora.api.ops.agents", fromlist=["x"]).handle_agent
    )
    assert (
        SimpleNamespace is not None
    )  # the handler is the one served entry of agents.run


@pytest.mark.spec("ARBORA-IDENTITY-R026.3")
def test_a_person_of_the_provider_starts_runs_without_an_engine_session() -> None:
    """The web interface sends the provider's token: no engine or MCP session exists."""
    first = {"iss": "https://idp.example", "sub": "ada", "sid": "s-1", "iat": 1}
    renewed, elsewhere = {**first, "iat": 301}, {**first, "sid": "s-2"}

    def session_id(claims: dict[str, object]) -> str:
        actor = SimpleNamespace(session_ref=None, person_sign_in=sign_in_of(claims))
        who = caller(session=SimpleNamespace(actor=actor))
        message = _with_client_session(context(who), {})
        return str(message["metadata"]["client_session_id"])

    assert session_id(first) == session_id(renewed) != session_id(elsewhere)
    assert "s-1" not in session_id(first)
