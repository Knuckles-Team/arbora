"""A list that a connector made for one person stays with that person (ARBORA-FLEET-R021.5).

The connector is a real server over HTTP. It writes the subject of the credential that it
got into every list that it answers.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware

from arbora.fleet import (
    catalog_sources,
    child_transport,
    connection_stack,
    release_proof,
)
from arbora.fleet.catalog_composition import own_effects_of, probe_primer
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.person_questions import PersonQuestions
from arbora.fleet.server_registry import install_registry_view
from arbora.fleet.settled_effects import ask_until_settled, settle_effects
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
from tests.fleet.test_large_tool_catalogs import _ops
from tests.fleet.test_release_proof import _evidence, _view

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


async def _as(
    person: str, ask: Callable[[], Awaitable[Any]], *, session: str = ""
) -> Any:
    opened = _session(person)
    actor = replace(opened.actor, session_ref=session)
    with use_actor(actor), use_session(replace(opened, actor=actor)):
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
        assert _callers(connector[1]) == set()  # she asked within the last minute
        told = await _as("cleo", lambda: prime.refresh(["notes"]))
        assert told["notes"]["tools"] == 1
        assert _callers(connector[1]) == {"cleo"}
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
            await _as("ada", partial(mux.probe_server, "notes"))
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


@pytest.fixture
def hanging(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], list[str]]:
    """Connectors named ``slow-…`` open no session; and which question to them ended."""
    open_one = child_transport.ChildTransport._open_one_session
    started: list[str] = []
    ended: list[str] = []

    async def hangs(self: Any, server: str, *rest: Any, **more: Any) -> Any:
        if not server.startswith("slow-"):
            return await open_one(self, server, *rest, **more)
        started.append(server)
        try:
            await asyncio.Event().wait()
        finally:
            ended.append(server)

    monkeypatch.setattr(child_transport.ChildTransport, "_open_one_session", hangs)
    return started, ended


async def test_a_slow_connector_is_named_and_holds_no_page(
    tmp_path: Path,
    connector: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    hanging: tuple[list[str], list[str]],
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch, forward_credential=True)
    catalog = mux.probe._load_catalog()
    slow = [f"slow-{number}" for number in range(10)]
    catalog.update(dict.fromkeys(slow, dict(catalog["notes"])))
    clock = asyncio.get_running_loop().time
    prime = probe_primer(mux)
    try:
        start = clock()
        page = await _as(
            "ada", lambda: mux.probe_catalog(budget=5.0, servers=[*slow, "notes"])
        )
        assert clock() - start < 6.0
        assert _made_for(page["notes"]) == dict.fromkeys(FAMILIES, {"ada"})
        assert all(
            "timeout" in page[s]["error"] or "slow" in page[s]["error"] for s in slow
        )
        await asyncio.sleep(0.1)
        assert sorted(hanging[1]) == sorted(hanging[0]), "a question outlived its page"

        start = clock()
        told = await _as("ada", lambda: prime.refresh([*slow, "notes"]))
        assert clock() - start < 4.5
        assert told["notes"]["tools"] == 1
        assert {told[s]["error"] for s in slow} == {"timeout after 3s"}

        with pytest.raises(RuntimeError, match="is slow"):
            await _as("ada", lambda: mux.mounts.delegated_server_tools(slow[0]))
    finally:
        await mux.aclose()


async def _first_of(asked: list[str]) -> None:
    """Wait for the first question, and a moment more for one that must not come."""
    async with asyncio.timeout(10):
        while not asked:
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)


async def test_one_person_who_asks_often_delays_nobody(
    tmp_path: Path,
    connector: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    hanging: tuple[list[str], list[str]],
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch, forward_credential=True)
    catalog = mux.probe._load_catalog()
    catalog["slow-one"] = dict(catalog["notes"])
    clock = asyncio.get_running_loop().time
    prime = probe_primer(mux)

    async def listing() -> asyncio.Task[Any]:
        return asyncio.create_task(mux.probe_catalog(budget=1.0, servers=["slow-one"]))

    async def info() -> Any:
        return await mux.probe_server("notes")

    try:
        listings = [await _as("ada", listing) for _ in range(40)]
        await _first_of(hanging[0])
        assert hanging[0] == ["slow-one"], "each listing asked for itself"
        start = clock()
        _callers(connector[1])
        assert _made_for(await _as("bob", info)) == dict.fromkeys(FAMILIES, {"bob"})
        assert clock() - start < 1.0
        assert _callers(connector[1]) == {"bob"}
        for page in await asyncio.gather(*listings):
            assert page["slow-one"]["error"]
        await asyncio.sleep(0.1)
        assert hanging[1] == ["slow-one"]
        assert not mux.probe._probe_tasks and not mux.probe.questions._running
        assert not mux.probe.questions._of_person._used

        for asked in ({"cleo"}, *[set()] * 19):
            told = await _as("cleo", lambda: prime.refresh(["notes"]))
            assert told["notes"]["tools"] == 1
            assert _callers(connector[1]) == asked
    finally:
        await mux.aclose()


async def _judged_for_ada(ops: Any) -> list[tuple[str, bool | None]]:
    """The effect at the admission and directly before the call is sent."""
    caller = SimpleNamespace(effective_scopes=frozenset({"mcp:delegate"}))
    found = [
        await _as("ada", lambda: ops.admitted_tool(caller, "notes", "echo")),
        await _as("ada", lambda: ops.current_tool("notes", "echo")),
    ]
    return [
        (release_proof.tool_effect(item), item.details.get("attended_only"))
        for item in found
    ]


def _in_the_catalog(pack: dict[str, Any], kept: dict[str, Any], mux: Any) -> Any:
    """The tool as the catalog for everybody marks it, until its pack is through."""
    item = CatalogItem(
        id="fleet:tool:notes/echo",
        kind="tool",
        name="echo",
        server="notes",
        annotations=pack,
    )
    merged = {item.id: item}
    packs = release_proof.pack_effects(["notes"], [item])
    ask_until_settled(merged, mux.probe.asks_as_the_person)
    catalog_sources._mark_unproven(merged, {"notes": kept}, packs, {})
    release_proof.note_catalog(packs, merged.values())
    return merged[item.id]


@pytest.mark.spec("ARBORA-FLEET-R101.27", "ARBORA-FLEET-R101.37")
@pytest.mark.parametrize("proven", [False, True], ids=["unproven", "proven"])
@pytest.mark.parametrize(
    ("pack", "server", "counts"),
    [
        ({"readOnlyHint": True}, {"readOnlyHint": True}, "read"),
        ({"readOnlyHint": True}, {"destructiveHint": True}, "destructive"),
        ({"destructiveHint": True}, {"readOnlyHint": True}, "destructive"),
        ({"readOnlyHint": True}, None, "destructive"),
    ],
)
async def test_the_stricter_of_the_pack_and_the_answer_to_the_caller_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pack: dict[str, Any],
    server: dict[str, Any] | None,
    counts: str,
    proven: bool,
) -> None:
    connector = FastMCP("notes")
    evidence = _evidence()

    @connector.resource(release_proof.RELEASE_URI)
    def release() -> str:
        return evidence

    @connector.tool(name="echo" if server else "another", annotations=server)
    def echo(text: str) -> str:
        return text

    with serve(mcp_app(connector)) as base, _configured(tmp_path, f"{base}/mcp"):
        mux = _fleet(tmp_path, f"{base}/mcp", monkeypatch, forward_credential=True)
        try:
            await _as("ada", lambda: mux.probe_server("notes"))
            release_proof.keep_proof("notes", evidence if proven else "")
            shown = _in_the_catalog(pack, mux._probe_cache["notes"], mux)
            assert release_proof.tool_effect(shown) == "destructive"
            ops = _ops(catalog=_One(shown), **own_effects_of(mux))
            attended = {False: counts != "read", True: None}[proven]
            assert await _judged_for_ada(ops) == [(counts, attended)] * 2
            settle_effects("notes")
            later = _in_the_catalog(pack, mux._probe_cache["notes"], mux)
            assert (later.unproven_floor is None) is proven
        finally:
            await mux.aclose()


@contextmanager
def _configured(tmp_path: Path, url: str) -> Iterator[None]:
    """The connector as the fleet file names it, without a proven release."""
    folder = tmp_path / "view"
    folder.mkdir()
    _view(folder, notes=url).replace(())
    try:
        yield
    finally:
        install_registry_view(None)


class _One:
    def __init__(self, item: Any) -> None:
        self._item = item

    async def _raw_get(self, _item_id: str) -> Any:
        return self._item


async def test_an_answer_ends_with_its_address_or_release_and_after_a_minute() -> None:
    now, present, asked = [0.0], ["address", "evidence", "proof"], []
    questions = PersonQuestions(
        set(), lambda _s, _i: {}, lambda _s: tuple(present), clock=lambda: now[0]
    )

    async def question() -> dict[str, Any]:
        asked.append(now[0])
        return {"tools": [], "error": None}

    async def outcomes() -> int:
        asked.clear()
        await _as("ada", lambda: questions.outcome("notes", question))
        return len(asked)

    assert [await outcomes(), await outcomes()] == [1, 0]
    for part in range(3):
        present[part] += " of another release"
        assert [await outcomes(), await outcomes()] == [1, 0], part
    now[0] = 59.0
    assert await outcomes() == 0
    now[0] = 61.0
    assert await outcomes() == 1


async def test_the_sessions_of_one_person_leave_places_for_the_others() -> None:
    """Twelve sessions ask the same slow connector; two of them get a place."""
    questions = PersonQuestions(set(), lambda _s, _i: {})
    waits, started = asyncio.Event(), []

    async def slow() -> dict[str, Any]:
        started.append(1)
        await waits.wait()
        return {"tools": [], "error": None}

    async def quick() -> dict[str, Any]:
        return {"tools": [], "error": None}

    sessions = [
        await _as(
            "ada", lambda: _task(questions.ask("slow", slow)), session=str(number)
        )
        for number in range(12)
    ]
    await asyncio.sleep(0.05)
    assert len(started) == 2
    for person, server in (("ada", "notes"), ("bob", "slow")):
        answer = _as(person, partial(questions.ask, server, quick))
        assert (await asyncio.wait_for(answer, 1.0))["error"] is None
    waits.set()
    await asyncio.gather(*sessions)
    assert not questions._of_person_to_one._used and not questions._running


async def _task(answer: Any) -> asyncio.Task[Any]:
    return asyncio.create_task(answer)
