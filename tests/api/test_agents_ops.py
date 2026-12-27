"""Agent task read records (ARBORA-OPS-R967)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.task_outputs import TaskOutputs
from arbora.a2a.task_projection import TaskProjection
from arbora.api.domain.a2a.models import (
    A2AListResult,
    A2ATask,
    A2ATaskState,
    A2ATaskStatus,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import agents
from tests.a2a.test_operation_bridge import session

_TASK_ID = f"a2a-{1:064x}"
_RECORD_KEYS = {
    "task_id",
    "agent_id",
    "state",
    "step",
    "updated_at_ms",
    "error_code",
    "run_id",
    "template",
    "graph",
    "parent",
    "choice",
    "budget",
    "goes_on_from",
    "open_questions",
    "unknown_calls",
    "events_incomplete",
    "record_unread",
    "message",
}


def _task(
    index: int,
    state: A2ATaskState,
    *,
    code: str | None = None,
    step: int = 0,
    run: str | None = "run-one",
) -> A2ATask:
    return A2ATask(
        id=f"a2a-{index:064x}",
        context_id=f"a2a-context-{index:064x}",
        status=A2ATaskStatus(state=state),
        metadata={
            "arbora": {
                "routing": {"agentName": "agent:one"},
                "step": step,
                "updatedAtMs": 1_700_000_000_000 + index,
                "errorCode": code,
                "runId": run,
            }
        },
    )


class _Service:
    def __init__(self, tasks: list[A2ATask]) -> None:
        self.tasks = tasks

    async def get_task(self, task_id: str) -> A2ATask | None:
        return next((t for t in self.tasks if t.id == task_id), None)

    async def list_tasks(self, *, cursor: str | None, limit: int) -> A2AListResult:
        return A2AListResult(tasks=self.tasks, next_cursor="next")


def _context(service: _Service) -> Any:
    caller = SimpleNamespace(session=session(frozenset({"kg:read"})))
    return SimpleNamespace(
        caller=caller, services={"a2a": service}, idempotency_key=None
    )


@pytest.mark.spec("ARBORA-OPS-R967")
def test_the_record_of_a_run_names_the_template_it_was_made_of() -> None:
    from arbora.a2a.agent_start import TEMPLATE_KEY
    from arbora.a2a.task_projection import _task_record_facts

    made_of = {
        "template_id": "shop/clerk",
        "entry_revision": 3,
        "definition_digest": "sha256:" + "a" * 64,
        "source_digest": "sha256:" + "b" * 64,
        "missing_tools": [],
        "missing_skills": ["stock"],
    }
    task = _task(1, A2ATaskState.WORKING)
    assert agents.task_record(task)["template"] is None
    facts = _task_record_facts({}, {TEMPLATE_KEY: made_of})
    task.metadata["arbora"]["template"] = facts["template"]
    assert agents.task_record(task)["template"] == made_of
    assert "template" not in _task_record_facts({}, {})


@pytest.mark.spec("ARBORA-OPS-R967")
@pytest.mark.asyncio
async def test_task_list_and_get_share_one_closed_record_with_state_vocabulary() -> (
    None
):
    wire = {
        A2ATaskState.SUBMITTED: "queued",
        A2ATaskState.INPUT_REQUIRED: "pending_approval",
        A2ATaskState.WORKING: "active",
        A2ATaskState.COMPLETED: "done",
        A2ATaskState.FAILED: "failed",
        A2ATaskState.REJECTED: "failed",
        A2ATaskState.CANCELED: "failed",
    }
    tasks = [
        _task(
            i,
            state,
            step=i,
            code="BOOM" if wire[state] == "failed" else None,
        )
        for i, state in enumerate(wire)
    ]
    context = _context(_Service(tasks))
    ops = {op.id: op for op in agents.operations()}
    listed = await agents.handle_agent(context, {"limit": 50}, ops["agents.tasks.list"])
    assert listed["value"]["next_cursor"] == "next"
    items = listed["value"]["items"]
    assert [item["state"] for item in items] == list(wire.values())
    for task, item in zip(tasks, items, strict=True):
        assert set(item) == _RECORD_KEYS
        got = await agents.handle_agent(
            context, {"task_id": task.id}, ops["agents.tasks.get"]
        )
        assert got["value"] == item
        assert item["task_id"] == task.id and item["agent_id"] == "agent:one"
        assert (item["error_code"] is None) == (item["state"] != "failed")
        assert item["run_id"] == "run-one"
    assert items[3]["step"] == 3 and items[0]["updated_at_ms"] == 1_700_000_000_000
    # The projection always names a run; a task built without one reads null.
    assert (
        agents.task_record(_task(9, A2ATaskState.WORKING, run=None))["run_id"] is None
    )
    with pytest.raises(ValidationError):
        agents.TaskRecord.model_validate({**items[0], "extra": 1})
    new = agents.TaskRecord.model_validate({**items[0], "state": "working"})
    assert (new.state, new.unknown_words) == ("unknown", {"state": "working"})
    with pytest.raises(ValidationError):
        agents.TaskRecord.model_validate({**items[0], "state": None})
    with pytest.raises(ValidationError):
        agents.TaskRecord.model_validate({**items[0], "step": -1})


@pytest.mark.spec("ARBORA-OPS-R967")
@pytest.mark.parametrize(
    ("stored", "named"), [({"a2a_run_id": "run-one"}, "run-one"), ({}, _TASK_ID)]
)
def test_the_run_id_is_the_stored_one_or_the_task_id_before_the_run_starts(
    stored: dict[str, str], named: str
) -> None:
    projection = TaskProjection(
        work_item_id=lambda task_id: f"work-item:{task_id}",
        engine=lambda *_args, **_options: None,
        outputs=TaskOutputs(),
    )
    task = projection._project(
        {
            "status": "submitted",
            "metadata": {"a2a_context_id": f"a2a-context-{1:064x}", **stored},
        },
        task_id=_TASK_ID,
    )
    record = agents.task_record(task)
    assert (record["state"], record["run_id"]) == ("queued", named)


@pytest.mark.spec("ARBORA-OPS-R967")
async def test_a_text_that_is_no_task_id_is_a_task_that_does_not_exist() -> None:
    class _Authority(_Service):
        async def get_task(self, task_id: str) -> A2ATask | None:
            WorkItemA2AAuthority._work_item_id(task_id)
            return None

    ops = {op.id: op for op in agents.operations()}
    for service in (_Authority([]), _Service([])):
        with pytest.raises(OperationRefused) as refused:
            await agents.handle_agent(
                _context(service), {"task_id": "no-task"}, ops["agents.tasks.get"]
            )
        assert refused.value.code == "NOT_FOUND"


@pytest.mark.spec("ARBORA-OPS-R989.2")
@pytest.mark.parametrize(
    ("asked", "stored", "code"),
    [
        ("no-task", None, "INVALID_ARGUMENT"),
        (_TASK_ID, None, "NOT_FOUND"),
    ],
)
async def test_a_cancel_that_never_left_says_why(
    monkeypatch: pytest.MonkeyPatch, asked: str, stored: Any, code: str
) -> None:
    """It is no lost answer: nothing was asked of the queue."""
    refused = await _cancelled(monkeypatch, asked, stored)
    assert isinstance(refused, OperationRefused)
    assert refused.code == code


@pytest.mark.spec("ARBORA-OPS-R989.2")
async def test_a_cancel_of_an_ended_task_answers_the_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer = await _cancelled(monkeypatch, _TASK_ID, {"status": "succeeded"})
    assert answer["value"]["status"]["state"] == "completed"


@pytest.mark.spec("ARBORA-CAPACITY-R756.6")
async def test_a_cancel_of_an_ended_task_that_the_caller_may_not_read_finds_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An administrator stops the run of another person, but never reads it."""
    refused = await _cancelled(monkeypatch, _TASK_ID, {"status": "succeeded"}, "")
    assert isinstance(refused, OperationRefused) and refused.code == "NOT_FOUND"


async def _cancelled(
    monkeypatch: pytest.MonkeyPatch,
    asked: str,
    stored: Any,
    readable: str = _TASK_ID,
) -> Any:
    """What the operation answers over the real authority and one stored work item."""
    from arbora import work_items

    def never(*_args: Any) -> str:
        raise AssertionError("the queue was asked")

    item = stored and {**stored, "metadata": {"a2a_run_id": "run-one"}}
    monkeypatch.setattr(work_items, "get_work_item", lambda *_args: item)
    monkeypatch.setattr(work_items, "request_cancel", never)
    monkeypatch.setattr(WorkItemA2AAuthority, "_owned", lambda *_args: bool(item))
    authority = object.__new__(WorkItemA2AAuthority)
    monkeypatch.setattr(authority, "_engine", lambda: (None, None))
    monkeypatch.setattr(authority, "_session", lambda _scope: session())

    class _Real(_Service):
        async def cancel_task(self, task_id: str) -> A2ATask:
            return await authority.cancel(task_id)

    ended = _task(0, A2ATaskState.COMPLETED).model_copy(update={"id": readable})
    ops = {op.id: op for op in agents.operations()}
    try:
        return await agents.handle_agent(
            _context(_Real([ended])), {"task_id": asked}, ops["agents.tasks.cancel"]
        )
    except OperationRefused as refused:
        return refused
