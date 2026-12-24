"""Who gets a run worker, and whose items a caller reads (ARBORA-OPS-R021.4.5.1.2.1)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.run_worker import CLAIM_REFUSED, RunWorker, RunWorkerRefused
from arbora.mcp_server import served_engine
from arbora.security.session import use_session
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
PERSON = session(frozenset({"kg:read", "kg:write"}))
PROCESS = replace(PERSON, actor=replace(PERSON.actor, actor_id="arbora-process"))
WHO = served_engine._principal_of(PERSON)


def _row(principal: str | None) -> dict[str, Any]:
    row: dict[str, Any] = {
        "work_item_id": str(principal),
        "kind": "orchestrator_task",
        "metadata": {},
    }
    if principal:
        row["submitter"] = {"principal": principal, "tenant": WHO[1]}
    return row


class _Reads:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows, self.asked = rows, []  # type: ignore[var-annotated]

    async def get(self, **asked: Any) -> Any:
        self.asked.append(asked)
        return self.rows[0]

    async def list(self, **asked: Any) -> Any:
        self.asked.append(asked)
        return {"items": self.rows, "next_cursor": None}


def _door(rows: list[dict[str, Any]], *, known: bool = True) -> tuple[Any, _Reads]:
    reads = _Reads(rows)

    async def supports(op: str) -> bool:
        assert op == "ClaimWorkItem.expected_submitter"
        return known

    client = SimpleNamespace(work_items=reads, supports=supports)
    engine = SimpleNamespace(
        work_item_graph="__control__",
        caller_work_items=SimpleNamespace(),
        process_read_client=lambda _graph: client,
        door_session=lambda: PROCESS,
    )
    return served_engine._TaskWorkItemEngine(engine), reads


def test_a_person_reads_no_item_of_another_submitter() -> None:
    other_work = {**_row(None), "kind": "something_else"}
    rows = [_row(WHO[0]), _row("somebody-else"), _row(None), other_work]
    door, reads = _door(rows)
    with use_session(PERSON):
        page = door.work_items.list(tenant=WHO[1])
    # The third row is a run of an older engine; the task authority compares its owner.
    assert page["items"] == [rows[0], rows[2]]
    # The engine leaves the others out before it fills a page (ARBORA-OPS-R021.4.5.1.2.1).
    asked = {"tenant": WHO[1], "include_submitter": True, "submitter": WHO[0]}
    assert reads.asked == [asked]
    for row, seen in zip(rows, (True, False, True, False), strict=True):
        with use_session(PERSON):
            found = _door([row])[0].work_items.get(tenant=WHO[1], work_item_id="i")
        assert (found is not None) is seen


def test_the_process_reads_every_item() -> None:
    rows = [_row(WHO[0]), _row(None)]
    door, reads = _door(rows)
    with use_session(PROCESS):
        assert door.work_items.list(tenant=WHO[1])["items"] == rows
    # It also learns when a held lease ends, so it finds the runs that a restart cut off.
    assert reads.asked == [
        {"tenant": WHO[1], "include_submitter": True, "include_lease_expiry": True}
    ]


def test_an_engine_without_the_submitter_opens_no_run_to_a_person() -> None:
    door, reads = _door([_row(None)], known=False)
    with use_session(PERSON):
        assert door.works_for_caller() is False
        with pytest.raises(RunWorkerRefused, match=CLAIM_REFUSED):
            door.run_worker(lambda _who: None)
        door.work_items.get(tenant=WHO[1], work_item_id="i")
    assert reads.asked == [{"tenant": WHO[1], "work_item_id": "i"}]
    with use_session(PROCESS):
        assert door.works_for_caller() is True


def test_the_worker_names_the_caller_of_the_session_and_the_process_gets_none() -> None:
    door, _ = _door([])
    with use_session(PERSON):
        worker = door.run_worker(lambda _who: None)
    assert isinstance(worker, RunWorker)
    assert worker._submitter == {"principal": WHO[0], "tenant": WHO[1]}
    with use_session(PROCESS):
        assert door.run_worker(lambda _who: None) is None


def test_only_the_process_takes_up_the_run_of_somebody_else() -> None:
    door, _ = _door([])
    asked: list[str] = []
    with use_session(PROCESS):
        worker = door.run_worker(lambda who: asked.append(who), submitter=WHO[0])
        assert worker._submitter == {"principal": WHO[0], "tenant": WHO[1]}
        assert worker._standing() is None and asked == [WHO[0]]
    with use_session(PERSON), pytest.raises(RunWorkerRefused, match=CLAIM_REFUSED):
        door.run_worker(lambda _who: None, submitter="somebody-else")


@pytest.mark.parametrize("known", [True, False])
def test_the_local_person_without_sign_in_runs_agents(
    monkeypatch: pytest.MonkeyPatch, known: bool
) -> None:
    """The engine sees one identity there, so the run is arbora's own on any engine."""
    from arbora.security import anonymous

    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    door, _ = _door([_row(None)], known=known)
    with use_session(anonymous.session()):
        assert door.works_for_caller() is True
        assert door.run_worker(lambda _who: None) is None
        assert door.work_items.get(tenant="local", work_item_id="i") is not None
