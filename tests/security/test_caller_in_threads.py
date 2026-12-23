"""A helper thread asks the engine as the caller, never as arbora (ARBORA-IDENTITY-R053)."""

from __future__ import annotations

import contextvars
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.mcp_server.backing.context_helpers import run_coro
from arbora.fleet_tool_call import run_coroutine
from arbora.mcp_server.served_engine import _ambient_session
from arbora.messaging import service
from arbora.security.error_surface import current_errors
from arbora.security.session import ScopeError, resolve_session, use_session
from tests._eg_fakes import service_session

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R053")

_WHO: contextvars.ContextVar[str] = contextvars.ContextVar("who", default="arbora")


async def _who(*_args: Any, **_kwargs: Any) -> tuple[str, Any]:
    return _WHO.get(), current_errors()


def _reach(_coro: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    _coro.close()
    speaker = SimpleNamespace(instance=lambda: SimpleNamespace(reach_user=_who))
    monkeypatch.setattr(service, "MessagingService", speaker)
    return service.reach_user_sync("hello")


@pytest.mark.asyncio
@pytest.mark.parametrize("helper", ["fleet", "handler", "message"])
async def test_a_helper_thread_keeps_the_caller(
    helper: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    helpers: dict[str, Any] = {
        "fleet": run_coroutine,
        "handler": run_coro,
        "message": lambda coro: _reach(coro, monkeypatch),
    }
    _WHO.set("a person")
    assert helpers[helper](_who()) == ("a person", current_errors())


@pytest.mark.asyncio
@pytest.mark.parametrize("helper", ["fleet", "handler", "message"])
async def test_a_person_without_the_right_is_refused_on_the_thread_too(
    helper: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """arbora holds the right and is the engine's fallback; the person does not hold it."""
    arbora = replace(
        service_session("acme", "__commons__"), scopes=frozenset({"security:admin"})
    )
    person = replace(arbora, scopes=frozenset({"kg:read"}))

    async def ask(*_args: Any, **_kwargs: Any) -> Any:
        assert _ambient_session(lambda: arbora) is person
        return resolve_session(required_scope="security:admin")

    def reach() -> Any:
        speaker = SimpleNamespace(instance=lambda: SimpleNamespace(reach_user=ask))
        monkeypatch.setattr(service, "MessagingService", speaker)
        return service.reach_user_sync("hello")

    helpers: dict[str, Any] = {
        "fleet": lambda: run_coroutine(ask()),
        "handler": lambda: run_coro(ask()),
        "message": reach,
    }
    with use_session(person), pytest.raises(ScopeError):
        helpers[helper]()
