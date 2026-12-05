"""One emit path with a bounded queue and one drain task (ARBORA-OPS-R960.2)."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from arbora.observer import drain as drain_module
from arbora.observer import emit as observer


@pytest.fixture(autouse=True)
def _fresh_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    observer._queue = None
    observer._dropped.clear()
    drain_module._failed.clear()
    import medulla.generated as generated

    monkeypatch.setattr(
        generated, "METHOD_IDS", frozenset(generated.METHOD_IDS) | {"ObserverAppend"}
    )


@pytest.mark.spec("ARBORA-OPS-R960.2")
async def test_emit_never_blocks_drops_when_full_and_drains_in_order() -> None:
    for number in range(observer.QUEUE_SIZE):
        assert observer.emit("admission", f"urn:arbora:op:{number}", "admitted")
    assert observer.emit("admission", "urn:arbora:op:over", "admitted") is False
    assert observer.dropped_total("admission") == 1

    sent: list[tuple[str, dict[str, Any], str]] = []

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        sent.append((method, params, tenant))
        return {"seq": len(sent)}

    task = asyncio.create_task(drain_module.drain(send))
    while observer.events().qsize():
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(sent) == observer.QUEUE_SIZE
    assert [params["subject"] for _, params, _ in sent[:3]] == [
        "urn:arbora:op:0",
        "urn:arbora:op:1",
        "urn:arbora:op:2",
    ]
    method, params, _ = sent[0]
    assert method == "ObserverAppend"
    assert params == {
        "kind": "admission",
        "subject": "urn:arbora:op:0",
        "state": "admitted",
        "refusal": "",
        "attrs": {},
    }


@pytest.mark.spec("ARBORA-OPS-R960.2")
async def test_a_failed_append_is_counted_and_the_drain_keeps_going() -> None:
    calls: list[str] = []

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        calls.append(params["subject"])
        if params["subject"].endswith("bad"):
            raise RuntimeError("engine down")
        return {"seq": 1}

    observer.emit("alert", "urn:arbora:alert:bad", "firing")
    observer.emit("alert", "urn:arbora:alert:good", "firing")
    task = asyncio.create_task(drain_module.drain(send))
    while observer.events().qsize():
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == ["urn:arbora:alert:bad", "urn:arbora:alert:good"]
    assert drain_module.append_failed_total("alert") == 1


@pytest.mark.spec("ARBORA-OPS-R960.2")
async def test_an_event_emitted_from_another_thread_reaches_the_drain_loop() -> None:
    seen: list[str] = []

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        seen.append(params["subject"])

    task = asyncio.create_task(drain_module.drain(send))
    await asyncio.sleep(0)
    worker = threading.Thread(
        target=observer.emit, args=("sandbox", "urn:arbora:run:t", "started")
    )
    worker.start()
    worker.join()
    for _ in range(50):
        if seen:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert seen == ["urn:arbora:run:t"]


@pytest.mark.spec("ARBORA-OPS-R960.2")
async def test_the_served_composition_starts_one_drain_task() -> None:
    from types import SimpleNamespace

    from arbora.mcp_server.served_background import _with_observer_drain

    sent: list[tuple[Any, ...]] = []

    class Pool:
        async def connected_client(self, context: Any, graph: str) -> Any:
            sent.append((context, graph))
            return object()

    bindings, startup = _with_observer_drain(
        {},
        Pool(),
        "g",
        lambda tenant: f"ctx:{tenant}",
        lambda: SimpleNamespace(tenant="t0"),
    )
    again, _ = _with_observer_drain(bindings, Pool(), "g", lambda t: t, lambda: None)
    assert again is bindings
    await startup()
    task = bindings["observer_drain"]["task"]
    assert task.get_name() == "arbora-observer-drain" and not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
