"""One emit path with a bounded queue (ARBORA-OPS-R960.2)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.observer.drain import append_request, drain
from arbora.observer.emit import EventQueue, ObserverEvent, emit, set_drop_hook


@pytest.mark.spec("ARBORA-OPS-R960.2")
@pytest.mark.asyncio
async def test_emit_never_blocks_drops_when_full_and_drains_in_order() -> None:
    counted: list[str] = []
    set_drop_hook(counted.append)
    queue = EventQueue(size=3)
    results = [
        emit("sandbox", subject=f"run-{i}", state="started", tenant="t", queue=queue)
        for i in range(5)
    ]
    assert results == [True, True, True, False, False]  # full: dropped, no raise
    assert counted == ["sandbox", "sandbox"]  # each drop is counted by kind
    # An invalid event never raises into the producer.
    assert emit("query", tenant="t", queue=queue) is False
    assert emit("sandbox", attrs={"api_token": "x"}, tenant="t", queue=queue) is False
    assert (
        emit(
            "sandbox", attrs={f"k{i}": "v" for i in range(17)}, tenant="t", queue=queue
        )
        is False
    )

    sent: list[ObserverEvent] = []
    done = asyncio.Event()

    async def send(event: ObserverEvent) -> Any:
        sent.append(event)
        if len(sent) == 3:
            done.set()

    task = asyncio.get_running_loop().create_task(drain(send, queue))
    await asyncio.wait_for(done.wait(), 2)
    task.cancel()
    assert [event.subject for event in sent] == ["run-0", "run-1", "run-2"]
    # The engine request omits absent fields.
    assert append_request(sent[0]) == {
        "kind": "sandbox",
        "attrs": {},
        "subject": "run-0",
        "state": "started",
    }


@pytest.mark.spec("ARBORA-OPS-R960.2")
@pytest.mark.asyncio
async def test_a_failed_append_does_not_stop_the_drain() -> None:
    queue = EventQueue()
    emit("alert", state="firing", tenant="t", queue=queue)
    emit("alert", state="resolved", tenant="t", queue=queue)
    seen: list[str | None] = []
    done = asyncio.Event()

    async def send(event: ObserverEvent) -> Any:
        seen.append(event.state)
        if event.state == "firing":
            raise RuntimeError("engine unavailable")
        done.set()

    task = asyncio.get_running_loop().create_task(drain(send, queue))
    await asyncio.wait_for(done.wait(), 2)
    task.cancel()
    assert seen == ["firing", "resolved"]
