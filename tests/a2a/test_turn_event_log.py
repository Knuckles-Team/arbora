"""The engine-backed A2A storage keeps a per-task turn-event log (ARBORA-A2A-R001.3.1)."""

from __future__ import annotations

import asyncio

import pytest
from scion_sdk.a2a import ForeignContextError

from tests.a2a.test_served_agent import Clock, Kv, host, message


async def _task(storage, context_id: str = "ctx-1") -> str:
    return (await storage.submit_task(context_id, message("hello")))["id"]


@pytest.mark.spec("ARBORA-A2A-R001.3.1")
def test_events_replay_after_a_cursor_in_order_across_a_restart() -> None:
    kv, clock = Kv(), Clock()

    async def scenario() -> None:
        first = host(kv, "person:one", clock)
        task_id = await _task(first)
        seqs = [
            await first.append_turn_event(task_id, {"kind": "status", "n": n})
            for n in range(12)
        ]
        assert seqs == list(range(1, 13))
        second = host(kv, "person:one", clock)  # a restart over the same entries
        tail = await second.turn_events_after("person:one", task_id, 9)
        assert [e["seq"] for e in tail] == [10, 11, 12]
        assert [e["n"] for e in tail] == [9, 10, 11]
        assert len(await second.turn_events_after("person:one", task_id, 0)) == 12
        assert await second.turn_events_after("person:one", task_id, 12) == []

    asyncio.run(scenario())


@pytest.mark.spec("ARBORA-A2A-R001.3.1")
def test_concurrent_appends_never_share_a_sequence() -> None:
    kv, clock = Kv(), Clock()

    async def scenario() -> None:
        storage = host(kv, "person:one", clock)
        task_id = await _task(storage)
        seqs = await asyncio.gather(
            *(storage.append_turn_event(task_id, {"n": n}) for n in range(8))
        )
        assert sorted(seqs) == list(range(1, 9))
        events = await storage.turn_events_after("person:one", task_id, 0)
        assert [e["seq"] for e in events] == list(range(1, 9))

    asyncio.run(scenario())


@pytest.mark.spec("ARBORA-A2A-R001.3.1")
def test_a_foreign_caller_or_task_is_refused_without_data() -> None:
    kv, clock = Kv(), Clock()

    async def scenario() -> None:
        owner = host(kv, "person:one", clock)
        task_id = await _task(owner)
        await owner.append_turn_event(task_id, {"n": 1})
        other = host(kv, "person:two", clock)
        with pytest.raises(ForeignContextError):
            await other.turn_events_after("person:two", task_id, 0)
        with pytest.raises(ForeignContextError):
            await owner.turn_events_after("person:two", task_id, 0)
        with pytest.raises(ForeignContextError):
            await owner.turn_events_after("person:one", "no-such-task", 0)

    asyncio.run(scenario())
