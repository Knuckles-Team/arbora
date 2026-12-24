"""A person creates, sees, pauses, resumes and deletes a schedule on a real engine."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.access.test_approval_decision_real_engine import (
    OWNER,
    Runtime,
    _prepare,
    enter_people,
    restore_operators,
)
from tests.test_real_boot import TENANT, _booted_stack
from tests.test_real_boot_governance import PERSON_ROLES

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

    async def _planned(self, op_id: str, params: Any) -> tuple[Any, dict[str, str]]:
        """The body and headers that confirm the preview of this write."""
        key = {"Idempotency-Key": uuid.uuid4().hex}
        body = {**params, "require_plan": True}
        shown = await self._post(op_id, body, **key)
        plan_ref = shown.json()["error"]["details"].get("plan_ref")
        assert plan_ref, (op_id, shown.text)
        return body, {**key, "Arbora-Plan-Ref": plan_ref}

    async def _confirmed(self, op_id: str, body: Any, headers: Any) -> dict[str, Any]:
        reply = await self._post(op_id, body, **headers)
        assert reply.status_code == httpx.codes.OK, (op_id, reply.text)
        return reply.json()["result"]["value"]

    async def write(self, op_id: str, **params: Any) -> dict[str, Any]:
        """Preview the write, then confirm exactly this preview."""
        return await self._confirmed(op_id, *await self._planned(op_id, params))

    async def remove(self, approver: _Person, op_id: str, **params: Any) -> None:
        """A confirmed removal does nothing until an approver has approved it."""
        body, headers = await self._planned(op_id, params)
        waits = (await self._post(op_id, body, **headers)).json()["error"]
        assert waits["code"] == "APPROVAL_REQUIRED", waits
        assert await self.schedule(params["name"])
        await approver.approve(waits["details"]["approval_id"])
        await self._confirmed(op_id, body, headers)

    async def approve(self, approval_id: str) -> None:
        shown = await self._post("approvals.get", {"approval_id": approval_id})
        assert shown.status_code == httpx.codes.OK, shown.text
        decision = {
            "approval_id": approval_id,
            "decision": "approved",
            "plan_digest": shown.json()["result"]["item"]["plan_digest"],
            "reason": "the schedule is not needed any more",
        }
        key = {"Idempotency-Key": uuid.uuid4().hex}
        decided = await self._post("approvals.decide", decision, **key)
        assert decided.status_code == httpx.codes.OK, decided.text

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
    def signed_in(token: str) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {token}"}
        return httpx.AsyncClient(
            base_url=stack["base_url"], headers=headers, timeout=60
        )

    approver = signed_in(stack["approver_token"])
    async with signed_in(stack["token"]) as client, approver:
        await steps(_Person(client), _Person(approver))


async def _a_schedule(person: _Person, _approver: _Person) -> None:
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


async def _an_end(person: _Person, approver: _Person) -> None:
    name = f"schedule-{uuid.uuid4().hex[:8]}"
    every = {"interval": {"every_ms": 1000, "start_ms": 0}}
    await person.write(
        "schedules.create", name=name, task_kind="association.refresh", spec=every
    )
    assert await person.schedule(name)
    await person.remove(approver, "schedules.delete", name=name)
    listed = await person.read("evolution.schedules.list")
    assert all(name not in row.values() for row in listed["items"])


async def _a_queued_job(person: _Person, _approver: _Person) -> None:
    """No worker of this stack takes a remote job, so it waits until it is stopped."""
    name = f"schedule-{uuid.uuid4().hex[:8]}"
    # A little ahead: the engine never fires a time that was over before the schedule was.
    once = {"one_shot": {"at_ms": int(time.time() * 1000) + 5000}}
    await person.write(
        "schedules.create", name=name, task_kind="association.remote", spec=once
    )
    job_id = (await person.fired(name))[0]["work_item_id"]
    stopped = await person.write("jobs.cancel", job_id=job_id)
    assert "Cancel" in json.dumps(stopped["state"]), stopped


@pytest.fixture(scope="module")
def stack() -> Any:
    held: dict[str, Any] = {}

    async def prepare(value: dict[str, Any]) -> None:
        runtime = Runtime(value)
        await _prepare(runtime, value["signer_key"])
        await enter_people(runtime, OWNER)
        # That emptied the role of an operator, which the scheduling person has.
        await restore_operators(runtime)

    def before_serve(value: dict[str, Any]) -> None:
        held["issuer"] = value["issuer"]
        asyncio.run(prepare(value))

    with _booted_stack(
        extra_token_roles=ROLES,
        before_serve=before_serve,
        signer_grants=(f"tenant:{TENANT}",),
    ) as booted:
        token = held["issuer"].token(OWNER, roles=PERSON_ROLES)
        yield {**booted, "approver_token": token}


@pytest.mark.parametrize("steps", [_a_schedule, _an_end, _a_queued_job])
def test_a_person_controls_it(stack: dict[str, Any], steps: Any) -> None:
    asyncio.run(_with_person(stack, steps))
