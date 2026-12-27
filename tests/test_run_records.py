"""Arbora's process writes the records of a run; the run's owner reads them."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import time
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs, run_records
from arbora.api.ops import run_replay
from arbora.mcp_server import served_engine
from arbora.security.session import current_session, use_session
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
PERSON = session(frozenset({"kg:read", "work:write", "work:submit"}))
PROCESS = replace(PERSON, actor=replace(PERSON.actor, actor_id="arbora-process"))
WHERE = "e.step = 1"


class Stored:
    """The served engine with its two clients told apart and nothing sent."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.created: list[tuple[str, dict[str, Any]]] = []
        # As over HTTP: only the door knows the session of arbora's process.
        self.engine = served_engine.ServedEngine(
            SimpleNamespace(), served_engine.no_process_session, lambda: PROCESS
        )

        def create(
            client: Any, _id: str, _label: str, properties: Any, *, key: str
        ) -> bool:
            self.created.append((type(client).__name__, dict(properties)))
            return True

        monkeypatch.setattr(self.engine, "_create", create)


def test_the_process_writes_a_persons_record_and_names_the_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = Stored(monkeypatch)
    event = {
        "type": "graph_complete",
        "run_id": "r",
        "principal": "somebody-else",
    }
    with use_session(PERSON):
        agent_runs.record_run_event(event, engine_provider=lambda: stored.engine)
    [(client, properties)] = stored.created
    assert client == "_ProcessReadClient"
    who = served_engine._principal_of(PERSON)
    assert (properties["principal"], properties["tenant"]) == who
    # The engine lets nobody else create or change a private row of this owner.
    assert properties["_owner_id"] == served_engine._session_context(PROCESS).agent_id
    assert properties["_shared_scope"] == "private"


ANOTHER = {"principal": "carl", "tenant": "somewhere"}


@pytest.mark.parametrize("kept", [True, False])
def test_an_id_that_somebody_else_took_is_not_a_written_record(
    monkeypatch: pytest.MonkeyPatch, kept: bool, caplog: pytest.LogCaptureFixture
) -> None:
    engine = Stored(monkeypatch).engine
    monkeypatch.setattr(engine, "_create", lambda *_a, **_k: False)
    monkeypatch.setattr(engine, "_cypher_rows", lambda *_a: ["row"] if kept else [])
    event = {"type": "error", "run_id": "r", "event_id": "e-1", "sequence": 1}
    with use_session(PERSON):
        agent_runs.record_run_event(event, engine_provider=lambda: engine)
    assert ("run event error of run r not persisted" in caplog.text) is not kept


@pytest.mark.parametrize("reads", ["person", "process"])
def test_every_read_names_the_writer_and_the_person_of_the_run(
    monkeypatch: pytest.MonkeyPatch, reads: str
) -> None:
    """A person never reads the records of another, whatever run or person they name."""
    asked: list[tuple[str, dict[str, Any]]] = []
    engine = Stored(monkeypatch).engine

    def rows(_client: Any, query: str, params: Any) -> list[Any]:
        asked.append((query, dict(params)))
        return ["kept"]

    monkeypatch.setattr(engine, "_cypher_rows", rows)
    given = {"run_id": "r", "principal": "carl", "tenant": "t", "writer": "carl"}
    with use_session(PERSON if reads == "person" else PROCESS):
        run_records.read_run_records(
            engine, {"submitter": ANOTHER}, WHERE, "e.payload", given
        )
    [(query, params)] = asked
    for name, field in (
        ("writer", "_owner_id"),
        ("principal", "principal"),
        ("tenant", "tenant"),
        ("run_id", "run_id"),
    ):
        assert f"e.{field} = ${name} " in query
    who = served_engine._principal_of(PERSON)
    expected = who if reads == "person" else tuple(ANOTHER.values())
    assert (params["principal"], params["tenant"]) == expected
    assert params["writer"] == served_engine._session_context(PROCESS).agent_id


def test_only_a_known_kind_of_record_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = Stored(monkeypatch)
    with use_session(PERSON):
        agent_runs.record_run_event(
            {"type": "approval", "run_id": "r"}, engine_provider=lambda: stored.engine
        )
        for label, kind in (("RunEvent", "approval"), ("Approval", "error")):
            with pytest.raises(ValueError, match="not a record of a run"):
                stored.engine.create_run_record("n", label, {"event_type": kind})
    assert stored.created == []


def test_every_event_of_a_run_of_the_harness_is_kept() -> None:
    from meristem.graph import executor

    calls = [
        node
        for node in ast.walk(ast.parse(inspect.getsource(executor)))
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "emit"
    ]
    named = [call.args[1] for call in calls if len(call.args) > 1]
    kinds = {one.value for one in named if isinstance(one, ast.Constant)}
    assert {"run_started", "run_parked", "graph_complete"} <= kinds
    assert kinds <= run_records.RUN_RECORD_KINDS


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
def test_what_a_run_went_without_is_kept_and_its_history_stays_readable() -> None:
    """A dropped event leaves a gap, and an unknown one ends the whole page."""
    import meristem.core.alternatives as alternatives

    source = ast.parse(inspect.getsource(alternatives))
    kinds = {
        str(node.args[0].value)
        for node in ast.walk(source)
        if isinstance(node, ast.Call)
        and getattr(node.func, "attr", "") == "_note"
        and isinstance(node.args[0], ast.Constant)
    }
    assert {"alternative_taken", "part_refused"} <= kinds
    order = ["run_started", "run_opened", *sorted(kinds), "graph_complete"]
    events = [
        {"type": kind, "run_id": "r", "event_id": kind, "sequence": number}
        for number, kind in enumerate(order, start=1)
    ]
    history = [{**one, "event_type": one["type"]} for one in events]
    assert kinds <= run_records.RUN_RECORD_KINDS
    assert run_replay.validate_history(history) == history
    rows = [{"payload": json.dumps(one)} for one in events]
    page = run_replay.project_page(rows, run_replay.RunEventsParams(run_id="r"))
    assert [one["type"] for one in page["events"]] == order
    assert page["terminal"] is True


def _engine(process: list[Any], own: list[Any]) -> Any:
    return SimpleNamespace(
        query_run_records=lambda *_a, **_k: process, query_cypher=lambda *_a: own
    )


@pytest.mark.parametrize(
    ("process", "item", "expected"),
    [
        (["kept"], {}, ["kept"]),
        ([], {}, ["old"]),
        # The engine names the submitter of a newer run: a person's record is not read.
        ([], {"submitter": {"principal": "bea", "tenant": "t"}}, []),
        (["kept"], {"submitter": {"principal": "bea", "tenant": "t"}}, ["kept"]),
    ],
)
def test_a_persons_own_record_counts_only_for_an_older_run(
    process: list[Any], item: dict[str, Any], expected: list[Any]
) -> None:
    rows, query = run_records.read_run_records(
        _engine(process, ["old"]), item, WHERE, "e.payload", {}
    )
    assert rows == expected
    assert query(WHERE, "e.payload", {}) == expected


@pytest.mark.spec("ARBORA-A2A-R001.10")
async def test_a_slow_engine_holds_up_nobody_while_it_keeps_a_record() -> None:
    """One loop serves every run, so a write that waits must not stop it."""
    from arbora.mcp_server.harness_ports import build_host_ports
    from arbora.mcp_server.host_context import build_host_context

    kept: list[Any] = []

    def create(_id: str, _label: str, properties: dict[str, Any]) -> bool:
        time.sleep(0.2)
        kept.append((properties["run_id"], properties["step"], current_session()))
        return True

    events: Any = build_host_ports(build_host_context()).events
    engine = SimpleNamespace(create_run_record=create)
    emit = partial(
        events.func, **{**events.keywords, "engine_provider": lambda: engine}
    )
    began = time.monotonic()
    with use_session(PERSON):
        for step in range(3):
            for run in ("a", "b"):
                emit({"type": "step_usage", "run_id": run, "step": step})
    assert time.monotonic() - began < 0.2, "the loop waited for the engine"
    while len(kept) < 6:
        await asyncio.sleep(0.01)
    assert [(step, who) for run, step, who in kept if run == "a"] == [
        (step, PERSON) for step in range(3)
    ]
