"""The second try of a message uses the delegation that the first try recorded.

A first try can record the delegation of its run and then stop, before the run exists.
The engine refuses a second record for the same run, so arbora reads the first one, as
the process of its host. Here the first try is played by the test: it records the
delegation as the same engine user, on the same engine.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest

from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.run_delegation import (
    EngineRunDelegations,
    _delegation_state,
    owner_ref_of,
    run_delegation_id,
)
from arbora.semantic_provisioning import CONTROL_GRAPH
from tests.access.test_approval_decision_real_engine import Runtime
from tests.test_real_boot import (
    BOOT_TIMEOUT_S,
    OPERATOR_SUBJECT,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    _boot_message,
    _person_id,
    _wait,
    pytestmark,
    stack,
)

__all__ = ["pytestmark", "stack"]


def _run_id(booted: dict[str, Any], key: str) -> str:
    owner = owner_ref_of(TENANT, _person_id(booted, OPERATOR_SUBJECT))
    return WorkItemA2AAuthority._task_id(TENANT, owner, key)


def _stream(booted: dict[str, Any], key: str) -> list[dict[str, Any]]:
    params = {"message": _boot_message("hi")}
    body = {"jsonrpc": "2.0", "id": key, "method": "message/stream", "params": params}
    headers = {"Authorization": f"Bearer {booted['token']}", "Idempotency-Key": key}
    url = f"{booted['base_url']}/a2a"
    answer = httpx.post(url, json=body, headers=headers, timeout=120)
    assert answer.status_code == 200, f"{answer.text}\n{booted['logs']()}"
    lines = answer.text.splitlines()
    events = [json.loads(line[6:]) for line in lines if line.startswith("data: ")]
    assert events, answer.text
    return events


async def _recorded(runtime: Runtime, run_id: str) -> dict[str, Any]:
    async with runtime.as_principal(PROCESS_SUBJECT, *ROLES) as client:
        delegation = run_delegation_id(run_id)
        state = await _delegation_state(client, CONTROL_GRAPH, delegation)
    assert state is not None, run_id
    return dict(state["record"])


async def _record_only(runtime: Runtime, run_id: str, like: dict[str, Any]) -> None:
    from medulla.generated.security import decode_identity, send_identity

    who, operations = like["principal"], tuple(like["operations"])

    async def send(op: Any) -> Any:
        async with runtime.as_principal(who, "identity:self") as client:
            return decode_identity(
                await send_identity(client, {"op": dict(op)}, CONTROL_GRAPH)
            )

    first_try = EngineRunDelegations(send)
    ends_at = like["expires_at"] // 1000
    ids: dict[str, Any] = {"task_id": run_id, "run_id": run_id, "ends_at": ends_at}
    await first_try.record(tenant=TENANT, principal=who, operations=operations, **ids)


def _agents_published(booted: dict[str, Any]) -> None:
    """Arbora serves before its own agents are there, and names the state of its start."""

    def published() -> bool:
        answer = httpx.get(f"{booted['base_url']}/health/ready", timeout=10)
        return answer.json().get("start") == "complete"

    _wait(published, timeout=BOOT_TIMEOUT_S, what="its agents", logs=booted["logs"])


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_a_second_try_runs_under_the_record_of_the_first(stack: dict[str, Any]) -> None:
    _agents_published(stack)
    runtime = Runtime(stack)
    known, stopped = uuid.uuid4().hex, uuid.uuid4().hex
    events = _stream(stack, known)
    assert all("error" not in event for event in events), events
    like = asyncio.run(_recorded(runtime, _run_id(stack, known)))

    run_id = _run_id(stack, stopped)
    asyncio.run(_record_only(runtime, run_id, like))
    before = asyncio.run(_recorded(runtime, run_id))
    events = _stream(stack, stopped)
    assert all("error" not in event for event in events), stack["logs"]()
    assert asyncio.run(_recorded(runtime, run_id)) == before
