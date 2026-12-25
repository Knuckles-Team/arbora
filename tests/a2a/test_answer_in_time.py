"""A caller who waits for a run is answered before its line ends (ARBORA-A2A-R001.8)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from arbora.core.caller_line import line_seconds_left, no_line, on_a_line
from arbora.core.settings import ArboraConfig
from tests.a2a.test_nonblocking_send import _follow, _headers, _send_body, _served_app
from tests.test_agents_run_end_to_end import FakeEngine, engine  # noqa: F401

pytestmark = [
    pytest.mark.spec("ARBORA-A2A-R001.8"),
    pytest.mark.usefixtures("linked_subjects"),
]


def _client(app: Any) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://served")


def test_a_long_run_is_answered_with_its_id_and_goes_on(
    engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_RUN_ANSWER_S", "0.3")
    app = _served_app(monkeypatch, 3.0, engine)

    async def scenario() -> tuple[dict[str, Any], list[str]]:
        async with _client(app) as client:
            answer = await client.post(
                "/a2a", headers=_headers("long-1"), json=_send_body(None)
            )
            assert answer.status_code == 200, answer.text
            task = answer.json()["result"]
            return task, await _follow(client, task["id"], deadline_s=30.0)

    task, states = asyncio.run(scenario())
    assert task["status"]["state"] in {"submitted", "working"}
    assert "agents.tasks.get" in task["metadata"]["arbora"]["nextStep"]
    assert states[-1] == "completed" and len(states) > 1
    assert engine.work_items.outcomes == ["succeeded"]


def test_a_caller_who_goes_away_does_not_end_the_run(
    engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _served_app(monkeypatch, 2.0, engine)

    async def scenario() -> None:
        async with _client(app) as client:
            call = client.post(
                "/a2a", headers=_headers("gone-1"), json=_send_body(None)
            )
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(call, timeout=1.0)
            for _ in range(200):
                if engine.work_items.outcomes:
                    return
                await asyncio.sleep(0.1)

    asyncio.run(scenario())
    assert engine.work_items.outcomes == ["succeeded"]


def test_only_a_caller_outside_of_arbora_has_a_line() -> None:
    assert line_seconds_left(25) is None
    with on_a_line("agents.run"):
        left = line_seconds_left(25)
        assert left is not None and 24 < left <= 25
        with no_line(), on_a_line("agents.run"):
            assert line_seconds_left(25) is None, "a run calls a door of its own"
        assert line_seconds_left(0.0) == 0.0
    with on_a_line("agents.plan_run"):
        assert line_seconds_left(25) is None, "a step of a plan answers the plan"


async def _mcp(op_id: str, invoke: Any) -> Any:
    from arbora.api.mcp.verbs import invoke_and_render

    projection: Any = SimpleNamespace(
        invoke=invoke, services=None, registry=SimpleNamespace(digest="d")
    )
    return await invoke_and_render(
        projection,
        SimpleNamespace(request_id="r"),
        op_id,
        {},
        plan_ref=None,
        idempotency_key="k",
        resolution=None,
    )


async def _http(op_id: str, invoke: Any) -> Any:
    from arbora.api.http.routes import make_endpoint
    from arbora.api.registry import Effect

    async def authenticate(_request: Any) -> Any:
        return SimpleNamespace(request_id="r", session=None)

    endpoint = make_endpoint(
        SimpleNamespace(id=op_id, effect=Effect.WRITE, surfaces=()),
        services=SimpleNamespace(registry=SimpleNamespace(digest="d")),
        authenticate=authenticate,
        invoke=invoke,
        response=lambda *_args: JSONResponse({}),
        generic=False,
    )
    app = Starlette(routes=[Route("/op", endpoint, methods=["POST"])])
    async with _client(app) as client:
        return await client.post("/op", json={}, headers={"idempotency-key": "k"})


@pytest.mark.parametrize("door", [_mcp, _http])
@pytest.mark.parametrize(
    ("op_id", "waits"), [("agents.run", True), ("agents.plan_run", False)]
)
async def test_each_door_says_that_a_line_waits(
    door: Any, op_id: str, waits: bool
) -> None:
    seen: list[float | None] = []

    async def invoke(*_args: Any, **_named: Any) -> Any:
        seen.append(line_seconds_left(25))
        return SimpleNamespace(code="OK", value={}, details={})

    await door(op_id, invoke)
    assert [left is not None for left in seen] == [waits]


@pytest.mark.parametrize("seconds", ["0", "-1"])
def test_a_time_that_answers_nobody_is_refused(
    monkeypatch: pytest.MonkeyPatch, seconds: str
) -> None:
    monkeypatch.setenv("ARBORA_RUN_ANSWER_S", seconds)
    with pytest.raises(ValidationError):
        ArboraConfig()
