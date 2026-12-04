"""Each producer calls ``emit`` and nothing else (ARBORA-OPS-R960.3 to R960.11)."""

from __future__ import annotations

import asyncio
import sys

import pytest

from arbora.api.domain.agent_host.port_services import SandboxProcessTable, run_iri
from arbora.observer import emit as observer


@pytest.fixture(autouse=True)
def _fresh_queue() -> None:
    observer._queue = None
    observer._dropped.clear()


def _drain() -> list[observer.ObserverEvent]:
    queue = observer.events()
    return [queue.get_nowait() for _ in range(queue.qsize())]


async def _exit_with(table: SandboxProcessTable, run: str, code: int) -> None:
    process = await table.spawn(
        run, [sys.executable, "-c", f"raise SystemExit({code})"]
    )
    await process.settled()


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_sandbox_spawn_and_exit_emit_started_and_finished() -> None:
    table = SandboxProcessTable(lambda *a: True, lambda: True)

    await _exit_with(table, "run-ok", 0)
    await _exit_with(table, "run-bad", 3)
    ok_started, ok_finished, bad_started, bad_finished = _drain()

    for event in (ok_started, ok_finished):
        assert event.kind == observer.ObserverKind.SANDBOX
        assert event.subject == run_iri("run-ok") == "urn:arbora:run:run-ok"
        assert event.refusal == ""
    assert (ok_started.state, dict(ok_started.attrs)) == ("started", {})
    assert (ok_finished.state, dict(ok_finished.attrs)) == (
        "finished",
        {"outcome": "ok"},
    )
    assert bad_started.subject == bad_finished.subject == run_iri("run-bad")
    assert dict(bad_finished.attrs) == {"outcome": "error"}


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_terminate_emits_one_finished_event_with_outcome_error_and_no_command() -> (
    None
):
    table = SandboxProcessTable(lambda *a: True, lambda: True)
    secret_argument = "--token=do-not-leak"
    process = await table.spawn(
        "run-term",
        [sys.executable, "-c", "import time; time.sleep(60)", secret_argument],
    )
    assert await process.alive()

    assert await table.terminate("run-term", process.process_id) is True
    await asyncio.sleep(0)
    started, finished = _drain()

    assert (started.state, finished.state) == ("started", "finished")
    assert dict(finished.attrs) == {"outcome": "error"}
    for event in (started, finished):
        assert event.subject == run_iri("run-term")
        assert secret_argument not in repr(event) and sys.executable not in repr(event)
    assert _drain() == []  # exactly one finished event


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_a_refused_spawn_emits_nothing() -> None:
    from arbora.api.domain.agent_host.port_services import SandboxProcessRefused

    unverified = SandboxProcessTable(lambda *a: True, lambda: False)
    denied = SandboxProcessTable(lambda *a: False, lambda: True)
    for table in (unverified, denied):
        with pytest.raises(SandboxProcessRefused):
            await table.spawn("run-x", [sys.executable, "-c", "pass"])
    assert _drain() == []
