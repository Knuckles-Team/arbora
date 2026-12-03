"""Task records of the agent task operations (ARBORA-OPS-R967)."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from arbora.api.domain.a2a.models import (
    A2AListResult,
    A2ATask,
    A2ATaskState,
    A2ATaskStatus,
)
from arbora.api.ops import agents


def _id(state: A2ATaskState) -> str:
    return "a2a-" + hashlib.sha256(state.value.encode()).hexdigest()


def _task(state: A2ATaskState, **meta: Any) -> A2ATask:
    return A2ATask(
        id=_id(state),
        context_id="a2a-context-" + "c" * 64,
        status=A2ATaskStatus(state=state, timestamp="2026-12-03T10:00:00Z"),
        metadata=meta,
    )


KEYS = {"task_id", "agent_id", "state", "step", "updated_at_ms", "error_code"}


@pytest.mark.spec("ARBORA-OPS-R967")
@pytest.mark.asyncio
async def test_task_list_and_get_share_one_closed_record_with_state_vocabulary() -> (
    None
):
    tasks = [
        _task(A2ATaskState.SUBMITTED),
        _task(A2ATaskState.INPUT_REQUIRED, agent_id="agent-1", step=2),
        _task(A2ATaskState.WORKING, step=5),
        _task(A2ATaskState.COMPLETED, step=9),
        _task(A2ATaskState.FAILED, error_code="POLICY_DENIED"),
        _task(A2ATaskState.REJECTED),
    ]

    class Service:
        async def get_task(self, task_id: str) -> A2ATask | None:
            return next((t for t in tasks if t.id == task_id), None)

        async def list_tasks(self, *, cursor: str | None, limit: int) -> A2AListResult:
            return A2AListResult(tasks=tasks, next_cursor="more")

    service = Service()
    listed = [
        agents.task_record(t)
        for t in (await service.list_tasks(cursor=None, limit=9)).tasks
    ]
    assert all(set(r) == KEYS for r in listed)
    assert [r["state"] for r in listed] == [
        "queued",
        "pending_approval",
        "active",
        "done",
        "failed",
        "failed",
    ]
    by_id = {r["task_id"]: r for r in listed}
    assert by_id[_id(A2ATaskState.INPUT_REQUIRED)]["agent_id"] == "agent-1"
    assert by_id[_id(A2ATaskState.INPUT_REQUIRED)]["step"] == 2
    assert by_id[_id(A2ATaskState.FAILED)]["error_code"] == "POLICY_DENIED"
    assert by_id[_id(A2ATaskState.REJECTED)]["error_code"] == "REJECTED"
    assert by_id[_id(A2ATaskState.COMPLETED)]["error_code"] is None
    assert by_id[_id(A2ATaskState.SUBMITTED)]["updated_at_ms"] == 1_796_292_000_000
    single = agents.task_record(
        await service.get_task(_id(A2ATaskState.WORKING)) or tasks[0]
    )
    assert single == by_id[_id(A2ATaskState.WORKING)]  # get and list share one record
    with pytest.raises(ValueError):
        agents.TaskRecord.model_validate({**single, "state": "paused"})
    with pytest.raises(ValueError):
        agents.TaskRecord.model_validate({**single, "step": -1})
