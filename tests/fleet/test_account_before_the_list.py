"""A server that lists nothing without an account says so at a call (ARBORA-IDENTITY-R059.6)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.errors import FleetRefusal
from arbora.core.fleet_errors import ToolNotCallable
from arbora.fleet.account_store import SignInNeeded
from arbora.fleet.catalog_composition import probe_primer
from arbora.fleet.person_questions import SIGN_IN, PersonQuestions, noting_a_sign_in
from tests.fleet.test_large_tool_catalogs import _ops
from tests.fleet.test_lists_of_a_person import _as, _One

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.6")


def _asked(*scopes: str) -> Any:
    return SimpleNamespace(effective_scopes=frozenset({"mcp:delegate", *scopes}))


class _Fleet:
    """One server that lists its tools only for a person who connected an account."""

    def __init__(self) -> None:
        self.connected, self.asked = False, 0
        self._probe_cache: dict[str, Any] = {}
        self.probe = self
        self._questions = PersonQuestions(set(), lambda _s, _i: {})

    def asks_as_the_person(self, _server: str) -> bool:
        return True

    async def outcome_for_the_caller(self, server: str, *, force: bool = False) -> Any:
        return await self._questions.outcome(server, self._question)

    async def _question(self) -> dict[str, Any]:
        self.asked += 1
        needed: dict[str, Any] = {}
        why = None if self.connected else SignInNeeded("notes")

        async def lists() -> None:
            _raised(why)

        try:
            await noting_a_sign_in("notes", lists, needed)
        except ExceptionGroup:
            return {"tools": [], "error": "failed", **needed}
        return {"tools": [{"name": "read"}], "error": None}

    async def probe_server(self, _server: str, **_: Any) -> Any:
        raise AssertionError("it answers only a person")


def _raised(why: Exception | None) -> None:
    if why is not None:
        raise ExceptionGroup("unhandled errors in a TaskGroup", [why])


async def _refusal(fleet: _Fleet, *scopes: str) -> Exception:
    primer = probe_primer(fleet)
    ops = _ops(catalog=_One(None), prime=primer, refresh=primer.refresh)
    with pytest.raises((FleetRefusal, ToolNotCallable)) as refused:
        await _as("ada", lambda: ops.admitted_tool(_asked(*scopes), "notes", "read"))
    return refused.value


async def test_the_call_says_that_the_account_is_missing() -> None:
    refused = await _refusal(_Fleet(), "fleet:control")
    assert isinstance(refused, FleetRefusal)
    assert refused.code == "INTERACTION_REQUIRED"
    assert str(refused.detail).startswith("sign-in to notes needed")


async def test_who_could_not_use_the_server_learns_nothing_of_it() -> None:
    assert isinstance(await _refusal(_Fleet()), ToolNotCallable)


async def test_a_connected_account_that_lacks_the_tool_is_no_missing_sign_in() -> None:
    fleet = _Fleet()
    fleet.connected = True
    assert isinstance(await _refusal(fleet, "fleet:control"), ToolNotCallable)


async def test_after_connecting_the_next_question_goes_to_the_server_at_once() -> None:
    fleet = _Fleet()

    async def told() -> Any:
        return await _as("ada", lambda: fleet.outcome_for_the_caller("notes"))

    assert (await told()).sign_in[0] == "INTERACTION_REQUIRED"
    fleet.connected = True
    assert (await told()).tools == 1
    before = fleet.asked
    assert (await told()).sign_in is None and fleet.asked == before


async def test_another_failure_is_no_missing_sign_in() -> None:
    needed: dict[str, Any] = {}

    async def fails() -> None:
        raise ConnectionError("away")

    with pytest.raises(ConnectionError):
        await noting_a_sign_in("notes", fails, needed)
    assert SIGN_IN not in needed
