"""A first run records one ``agent_run`` delegation through the real path (ARBORA-A2A-R001.2.2).

The released engine's delegation record carries ``kind``, ``run_id`` and ``operations``;
admission records the one ``agent_run`` delegation the engine expects before the run
starts.
"""

from __future__ import annotations

import asyncio

import pytest

from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.run_delegation import EngineRunDelegations, run_delegation_id
from arbora.a2a.run_lifecycle import _RUN_LEASE_SECONDS
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.session import use_session
from tests.a2a._agent_run_delegation import DelegationStore, ReclaimWorkItems
from tests.a2a.test_operation_bridge import session
from tests.test_agents_run_end_to_end import FakeEngine

TASK = "a2a-" + "c" * 64


@pytest.mark.spec("ARBORA-FLEET-R133")
@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_a_first_run_records_one_agent_run_delegation() -> None:
    store = DelegationStore()
    engine = FakeEngine()
    engine.work_items = ReclaimWorkItems(store)
    now = 1_000.0
    authority = WorkItemA2AAuthority(
        lambda: engine,
        origins=RunOriginRegistry(),
        delegations=EngineRunDelegations(
            store.send, clock=lambda: now, lease_s=_RUN_LEASE_SECONDS
        ),
        config=RuntimeConfig(),
    )

    async def admit() -> dict[str, object]:
        who = session(frozenset({"kg:read", "kg:write"}))
        with use_session(who):
            return await authority._with_delegation(
                {"a": 1}, engine, session=who, task_id=TASK, agent_name="helper"
            )

    metadata = asyncio.run(admit())
    delegation_id = run_delegation_id(TASK)
    assert metadata == {"a": 1, "delegation_id": delegation_id}
    [sent] = store.sent
    assert sent["family"] == "delegation" and sent["op"] == "record"
    assert sent["request"]["work_item_id"] == delegation_id
    record = sent["request"]["record"]
    assert record["kind"] == "agent_run" and record["run_id"] == TASK
    assert record["operations"] == ["agent:helper"] and record["tool"] == ""
    assert record["tenant"] == "tenant:one" and record["principal"] == "person:one"
    assert record["expires_at"] == int(now * 1000) + int(_RUN_LEASE_SECONDS * 3000)
