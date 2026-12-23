"""A person creates, sees, pauses, resumes and deletes a schedule on a real engine."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.test_real_boot import _booted_stack

pytestmark = [pytest.mark.real_boot, pytest.mark.timeout(900)]

#: The engine looks at its schedules every few seconds.
FIRES_WITHIN_S = 120.0
ROLES = ("loops:read", "loops:control", "ops:read", "jobs:write")


class _Person:
    """One signed-in person who confirms what an operation wants confirmed."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def _post(self, op_id: str, body: Any, **headers: str) -> httpx.Response:
        return await self._client.post(
            f"/api/v1/ops/{op_id}", json=body, headers=headers
        )

    async def read(self, op_id: str, **params: Any) -> dict[str, Any]:
        reply = await self._post(op_id, params)
        assert reply.status_code == httpx.codes.OK, (op_id, reply.text)
        return reply.json()["result"]["value"]

    async def write(self, op_id: str, **params: Any) -> dict[str, Any]:
        """Preview the write, then confirm exactly this preview."""
        key = {"Idempotency-Key": uuid.uuid4().hex}
        body = {**params, "require_plan": True}
        shown = await self._post(op_id, body, **key)
        plan_ref = shown.json()["error"]["details"].get("plan_ref")
        assert plan_ref, (op_id, shown.text)
        reply = await self._post(op_id, body, **key, **{"Arbora-Plan-Ref": plan_ref})
        assert reply.status_code == httpx.codes.OK, (op_id, reply.text)
        return reply.json()["result"]["value"]

    async def fired(self, name: str) -> list[dict[str, Any]]:
        """The windows that ran, once the engine has looked at its schedules."""
        until = time.monotonic() + FIRES_WITHIN_S
        while time.monotonic() < until:
            ticks = (await self.read("schedules.runs", name=name))["ticks"]
            if ran := [tick for tick in ticks if tick["outcome"] != "skipped"]:
                return ran
            await asyncio.sleep(2)
        return []

    async def schedule(self, name: str) -> dict[str, Any]:
        listed = await self.read("evolution.schedules.list")
        return next(row for row in listed["items"] if name in row.values())


async def _with_person(stack: dict[str, Any], steps: Any) -> None:
    headers = {"Authorization": f"Bearer {stack['token']}"}
    async with httpx.AsyncClient(
        base_url=stack["base_url"], headers=headers, timeout=60
    ) as client:
        await steps(_Person(client))


async def _a_schedule(person: _Person) -> None:
    name = f"schedule-{uuid.uuid4().hex[:8]}"
    every = {"interval": {"every_ms": 1000, "start_ms": int(time.time() * 1000)}}
    await person.write(
        "schedules.create", name=name, task_kind="association.refresh", spec=every
    )
    created = await person.schedule(name)
    assert '"every_ms":1000' in created["expression"]
    assert created["state"] == "active"
    assert await person.fired(name)
    await person.write("schedules.pause", name=name)
    assert (await person.schedule(name))["state"] == "paused"
    await person.write("schedules.resume", name=name)
    assert (await person.schedule(name))["state"] == "active"


async def _an_end(person: _Person) -> None:
    name = f"schedule-{uuid.uuid4().hex[:8]}"
    every = {"interval": {"every_ms": 1000, "start_ms": 0}}
    await person.write(
        "schedules.create", name=name, task_kind="association.refresh", spec=every
    )
    assert await person.schedule(name)
    await person.write("schedules.delete", name=name)
    listed = await person.read("evolution.schedules.list")
    assert all(name not in row.values() for row in listed["items"])


async def _a_queued_job(person: _Person) -> None:
    """Nothing in this stack works on the queue, so the job waits until it is stopped."""
    name = f"schedule-{uuid.uuid4().hex[:8]}"
    once = {"one_shot": {"at_ms": int(time.time() * 1000)}}
    await person.write(
        "schedules.create", name=name, task_kind="association.refresh", spec=once
    )
    job_id = (await person.fired(name))[0]["work_item_id"]
    stopped = await person.write("jobs.cancel", job_id=job_id)
    assert "Cancel" in json.dumps(stopped["state"]), stopped


@pytest.fixture(scope="module")
def stack() -> Any:
    with _booted_stack(extra_token_roles=ROLES) as booted:
        yield booted


@pytest.mark.parametrize("steps", [_a_schedule, _an_end, _a_queued_job])
def test_a_person_controls_it(stack: dict[str, Any], steps: Any) -> None:
    asyncio.run(_with_person(stack, steps))
