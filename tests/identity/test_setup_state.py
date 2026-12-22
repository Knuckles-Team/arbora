"""The sign-in page says when no administrator exists, and nothing else (ARBORA-IDENTITY-R013.6)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.identity.browser_runtime import BrowserAuthApplication
from arbora.identity.setup_state import SetupState

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R013.6")


class Refused(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Answers of ``config.get`` in order; an exception is raised."""
    answers: list[Any] = []

    async def send(_client: Any, params: Any, _graph: str) -> Any:
        assert params == {"op": {"family": "config", "op": "get"}}
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("medulla.generated.security.send_identity", send)
    return answers


def test_only_an_unclaimed_store_is_told_and_a_claimed_one_is_asked_once(
    engine: list[Any],
) -> None:
    unclaimed = Refused("IDENTITY_NOT_INITIALIZED")
    engine[:] = [unclaimed, unclaimed, SimpleNamespace(payload={})]
    state = SetupState(object(), "g")

    async def ask() -> list[Any]:
        return [await state.answer() for _ in range(5)]

    told = {"setup_required": True}
    assert asyncio.run(ask()) == [told, told, {}, {}, {}]
    assert engine == []


@pytest.mark.parametrize(
    "fault",
    [ConnectionError("down"), TimeoutError(), Refused("IDENTITY_NOT_AUTHORIZED")],
)
def test_an_engine_that_does_not_answer_tells_nothing_and_is_asked_again(
    fault: Exception, engine: list[Any]
) -> None:
    engine[:] = [fault, Refused("IDENTITY_NOT_INITIALIZED")]
    state = SetupState(object(), "g")
    assert asyncio.run(state.answer()) == {}
    assert asyncio.run(state.answer()) == {"setup_required": True}


def test_the_session_answer_of_a_visitor_holds_exactly_one_more_field(
    engine: list[Any],
) -> None:
    engine[:] = [Refused("IDENTITY_NOT_INITIALIZED"), SimpleNamespace(payload={})]
    app = BrowserAuthApplication(
        object(),
        object(),
        graph="g",
        origin="https://web.test",
        issuer=object(),
        caller=object(),
    )
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/auth/session",
        "scheme": "https",
        "headers": [(b"host", b"web.test")],
    }

    async def ask() -> tuple[int, Any]:
        response = await app._response(scope, None)
        return response.status_code, json.loads(response.body)

    usual = {"authenticated": False, "mode": "local", "roles": [], "webui_role": None}
    assert asyncio.run(ask()) == (200, {**usual, "setup_required": True})
    assert asyncio.run(ask()) == (200, usual)


def test_a_long_outage_writes_one_line_and_not_one_for_each_visitor(
    engine: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    engine[:] = [ConnectionError("down")] * 5
    state = SetupState(object(), "g")
    for _ in range(5):
        assert asyncio.run(state.answer()) == {}
    assert [r.levelname for r in caplog.records].count("WARNING") == 1
