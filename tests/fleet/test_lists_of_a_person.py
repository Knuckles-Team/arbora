"""A list that a connector made for one person stays with that person (ARBORA-FLEET-R021.5).

The connector is a real server over HTTP. It writes the subject of the credential that it
got into every list that it answers.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware

from arbora.fleet import child_transport, connection_stack
from arbora.fleet.catalog_composition import probe_primer
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.security.actor_context import use_actor
from arbora.security.session import use_session
from tests.fleet.external_support import SpyApp, mcp_app, serve
from tests.fleet.test_connection_of_nobody import (
    _by_read,
    _by_task,
    _by_tool,
    _callers,
    _fleet,
    _session,
    _Tasks,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R021.5")

FAMILIES = ("tools", "resources", "resource_templates", "native_prompts")


def _caller() -> str:
    said = get_http_headers(include_all=True).get("authorization", "")
    if not said:
        return "nobody"
    token = said.removeprefix("Bearer ")
    return str(jwt.decode(token, options={"verify_signature": False})["sub"])


class _ListsOfTheCaller(Middleware):
    async def _named(self, context: Any, call_next: Any) -> Any:
        described = {"description": f"made for {_caller()}"}
        return [item.model_copy(update=described) for item in await call_next(context)]

    on_list_tools = _named
    on_list_resources = _named
    on_list_resource_templates = _named
    on_list_prompts = _named


@pytest.fixture
def connector() -> Iterator[tuple[str, SpyApp]]:
    server = FastMCP("notes", middleware=[_ListsOfTheCaller()])
    server.add_extension(_Tasks())

    @server.tool(annotations={"readOnlyHint": True})
    def echo(text: str) -> dict[str, str]:
        return {"text": text}

    @server.resource("note://one")
    def note() -> str:
        return "text"

    @server.resource("note://by/{name}")
    def by_name(name: str) -> str:
        return name

    @server.prompt
    def ask() -> str:
        return "text"

    app = mcp_app(server)
    with serve(app) as base:
        yield f"{base}/mcp", app


async def _as(person: str, ask: Callable[[], Awaitable[Any]]) -> Any:
    with use_actor(_session(person).actor), use_session(_session(person)):
        return await ask()


def _made_for(info: dict[str, Any]) -> dict[str, set[str]]:
    return {
        family: {row["description"].removeprefix("made for ") for row in info[family]}
        for family in FAMILIES
    }


async def _shared_items(mux: MCPMultiplexer) -> tuple[Any, ...]:
    """What the catalog that everybody reads takes from the probes, without a pack."""

    async def nothing() -> Any:
        return SimpleNamespace(servers=())

    async def live() -> Any:
        return dict(mux._probe_cache)

    async def no_entries() -> Any:
        return ()

    return await CombinedFleetSource(verified=nothing, live=live, sdk=no_entries)()


async def test_each_person_gets_the_lists_made_for_them(
    tmp_path: Path, connector: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch, forward_credential=True)
    try:
        for person in ("ada", "bob", "ada"):
            info = await _as(person, lambda: mux.probe_server("notes"))
            assert info["error"] is None
            assert _made_for(info) == dict.fromkeys(FAMILIES, {person})
        whole = await _as("bob", mux.probe_catalog)
        assert _made_for(whole["notes"]) == dict.fromkeys(FAMILIES, {"bob"})
        kept = json.dumps(mux._probe_cache, default=str)
        assert "ada" not in kept and "bob" not in kept and "echo" not in kept
        assert await _shared_items(mux) == ()
    finally:
        await mux.aclose()


async def test_the_lists_of_an_ordinary_connector_serve_everybody(
    tmp_path: Path, connector: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch)
    try:
        for person in ("ada", "bob"):
            info = await _as(person, lambda: mux.probe_server("notes"))
            assert _made_for(info) == dict.fromkeys(FAMILIES, {"nobody"})
        assert "echo" in {item.name for item in await _shared_items(mux)}
    finally:
        await mux.aclose()


async def test_nobody_joins_the_running_question_of_another(
    tmp_path: Path, connector: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch, forward_credential=True)

    async def started() -> asyncio.Task[Any]:
        return mux.probe._ensure_probing("notes", force=False, timeout=None)

    try:
        running = {person: await _as(person, started) for person in ("ada", "bob")}
        for person, task in running.items():
            assert _made_for(await task) == dict.fromkeys(FAMILIES, {person})
    finally:
        await mux.aclose()


async def test_nothing_is_asked_in_a_persons_name_after_their_request(
    tmp_path: Path, connector: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch, forward_credential=True)
    prime = probe_primer(mux)
    try:
        await _as("ada", lambda: prime(["notes"]))
        assert _callers(connector[1]) == {"ada"}
        await _as("bob", lambda: prime(["notes"]))  # known a moment ago: no question
        assert _callers(connector[1]) == set()
        mux._probe_cache["notes"]["probed_at"] = 0.0
        await _as("bob", lambda: prime(["notes"]))
        assert _callers(connector[1]) == {"bob"}
        assert not prime._background
        told = await _as("ada", lambda: prime.refresh(["notes"]))
        assert told["notes"]["tools"] == 1
        assert _callers(connector[1]) == {"ada"}
    finally:
        await mux.aclose()


async def test_a_changed_list_on_a_connection_of_a_person_reaches_nobody_else(
    tmp_path: Path, connector: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    listening: list[list[Any]] = []

    def handler(_self: Any, _server: str, holder: list[Any]) -> Any:
        listening.append(holder)

        async def ignore(_message: Any) -> None:
            return None

        return ignore

    monkeypatch.setattr(
        child_transport.ChildTransport, "_child_message_handler", handler
    )
    for of_the_caller, sessions in ((True, 0), (False, 1)):
        mux = _fleet(
            tmp_path, connector[0], monkeypatch, forward_credential=of_the_caller
        )
        try:
            await _as("ada", lambda ask=mux: ask.probe_server("notes"))
        finally:
            await mux.aclose()
        assert len(listening.pop()) == sessions


@pytest.mark.parametrize("way", [_by_task, _by_tool, _by_read])
async def test_an_answer_counts_although_its_connection_does_not_close(
    tmp_path: Path,
    connector: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    way: Callable[[MCPMultiplexer, str], Awaitable[Any]],
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch, forward_credential=True)
    opened = child_transport.ChildTransport._open_one_session

    async def fails_at_the_end(self: Any, name: str, cfg: Any, stack: Any, *more: Any):
        async def end() -> None:
            raise RuntimeError("the end failed")

        stack.push_async_callback(end)
        return await opened(self, name, cfg, stack, *more)

    monkeypatch.setattr(
        child_transport.ChildTransport, "_open_one_session", fails_at_the_end
    )
    try:
        assert await _as("ada", lambda: way(mux, "ada"))
        assert "did not close cleanly" in caplog.text
    finally:
        await mux.aclose()


async def test_an_end_that_hangs_is_cut_and_a_failed_question_still_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(connection_stack, "CLOSE_TIMEOUT_S", 0.05)

    async def answer() -> str:
        async with connection_stack.connection_stack("notes") as stack:
            stack.push_async_callback(asyncio.sleep, 30)
            return "done"

    assert await asyncio.wait_for(answer(), 5) == "done"
    assert "notes did not close cleanly" in caplog.text
    with pytest.raises(ValueError, match="no answer"):
        async with connection_stack.connection_stack("notes"):
            raise ValueError("no answer")
