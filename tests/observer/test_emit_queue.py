"""``emit`` never blocks, never raises and drops when the queue is full (ARBORA-OPS-R960.2 emit path)."""

from __future__ import annotations

import json

import pytest

from arbora.observer import emit as observer


@pytest.fixture(autouse=True)
def _fresh_queue() -> None:
    observer._queue = None
    observer._dropped.clear()


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_emit_never_blocks_and_drops_the_new_event_when_full() -> None:
    for number in range(observer.QUEUE_SIZE):
        assert observer.emit("sandbox", f"urn:arbora:run:{number}", "started") is True
    assert observer.emit("sandbox", "urn:arbora:run:over", "started") is False
    assert observer.emit("admission", "urn:arbora:op:x", "admitted") is False
    assert observer.dropped_total("sandbox") == 1
    assert observer.dropped_total("admission") == 1
    first = observer.events().get_nowait()
    assert first.subject == "urn:arbora:run:0"  # the queued events keep their order


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_an_event_over_the_limits_is_refused_without_raising() -> None:
    assert observer.emit("sandbox", "", "started") is False
    assert observer.emit("not-a-kind", "urn:arbora:run:1", "started") is False
    assert observer.emit("sandbox", "urn:x", "started", attrs={"k": "v" * 300}) is False
    assert observer.emit("sandbox", "urn:x", "bad\nstate") is False
    assert observer.events().qsize() == 0
    with pytest.raises(observer.EventRefused):
        observer.validate("sandbox", "urn:x", "s", "", {str(n): "v" for n in range(17)})


@pytest.mark.spec("ARBORA-OPS-R960.11")
def test_the_eleven_kinds_and_a_json_safe_event() -> None:
    assert [k.value for k in observer.ObserverKind] == [
        "admission", "release_gate", "ci_gate", "alert", "security_audit",
        "remediation", "evolution_proposal", "a2a_handoff", "sandbox", "query", "decision",
    ]  # fmt: skip
    event = observer.validate("sandbox", "urn:x", "started", "", {"outcome": "ok"})
    json.dumps({"attrs": dict(event.attrs), "kind": event.kind.value})
