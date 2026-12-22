"""Arbora's process writes the records of a run; the run's owner reads them."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs, run_records
from arbora.mcp_server import served_engine
from arbora.security.session import use_session
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
PERSON = session(frozenset({"kg:read", "work:write", "work:submit"}))
PROCESS = replace(PERSON, actor=replace(PERSON.actor, actor_id="arbora-process"))
QUERY = "MATCH (e) RETURN e"


class Stored:
    """The served engine with its two clients told apart and nothing sent."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.created: list[tuple[str, dict[str, Any]]] = []
        self.engine = served_engine.ServedEngine(SimpleNamespace(), lambda: PROCESS)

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


def _engine(process: list[Any], own: list[Any]) -> Any:
    return SimpleNamespace(
        query_run_records=lambda *_a: process, query_cypher=lambda *_a: own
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
        _engine(process, ["old"]), item, QUERY, {}
    )
    assert rows == expected
    assert query(QUERY, {}) == expected
