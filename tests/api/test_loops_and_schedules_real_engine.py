"""A person sees, starts, pauses and stops a loop and a schedule on a real engine."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.test_real_boot import _booted_stack

pytestmark = [pytest.mark.real_boot, pytest.mark.timeout(900)]

ROLES = ("loops:read", "loops:control", "ops:read")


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
    print("runs", await person.read("schedules.runs", name=name))
    await person.write("schedules.pause", name=name)
    assert (await person.schedule(name))["state"] == "paused"
    await person.write("schedules.resume", name=name)
    assert (await person.schedule(name))["state"] == "active"


async def _a_loop(person: _Person) -> None:
    """A loop's schedule carries the loop's id; pausing the loop pauses that schedule."""
    loop = f"loop-{uuid.uuid4().hex[:8]}"
    every = {"interval": {"every_ms": 60_000, "start_ms": 0}}
    await person.write(
        "schedules.create", name=loop, task_kind="association.refresh", spec=every
    )
    print("started", await person.write("evolution.loops.run", loop_id=loop))
    print("status", await person.read("evolution.loops.status", loop_id=loop))
    paused = await person.write("evolution.loops.pause", loop_id=loop)
    assert paused == {"state": "paused"}
    assert (await person.schedule(loop))["state"] == "paused"
    print("status after", await person.read("evolution.loops.status", loop_id=loop))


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


@pytest.fixture(scope="module")
def stack() -> Any:
    with _booted_stack(extra_token_roles=ROLES) as booted:
        yield booted


@pytest.mark.parametrize("steps", [_a_schedule, _a_loop, _an_end])
def test_a_person_controls_it(stack: dict[str, Any], steps: Any) -> None:
    asyncio.run(_with_person(stack, steps))
