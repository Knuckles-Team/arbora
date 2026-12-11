"""The code-mode benchmark against sequential calls (ARBORA-PTE-R007).

The benchmark compares code mode — one program calling several tools in one
``execution.run`` — against sequential ``fleet.call`` for the same tools, and
measures the door round trips and the wall time each mode costs over a
stubbed door. ``execution.run`` is not registered on this branch, so the
benchmark drives the ``execution.run`` request against the ARBORA-PTE-R001
interface: one call carries the program text and the composed result answers.
The row needs ``execution.run`` to land for the served verification.

The benchmark stubs the door only; it never stubs production code. The
sequential side enters through the production client path
:func:`arbora.client.invoke.invoke` with its registry-digest check.

Universe: one stubbed door, a program of four tool calls and a fixed door
latency per served call. Known-bad: a fan-out driver that makes one door call
per tool refuses the comparison; an empty program measures nothing and
refuses.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import pytest

from arbora.client._models import registry_digest
from arbora.client.http import HttpTransport
from arbora.client.invoke import invoke

# spec: ARBORA-PTE-R007

#: The fixed door latency each served call charges (ARBORA-PTE-R007).
LATENCY_S = 0.05

#: The benchmark universe: four tool calls, one program that composes them.
TOOLS = ("alpha", "beta", "gamma", "delta")
PROGRAM = """
results = []
results.append(await call("alpha", {}))
results.append(await call("beta", {}))
results.append(await call("gamma", {}))
results.append(await call("delta", {}))
print(results)
"""


class BenchmarkRefused(Exception):
    """The benchmark refuses: a structural violation of the comparison."""


@dataclass(frozen=True)
class Measurement:
    """One mode's measurement: door round trips and wall time."""

    round_trips: int
    wall_s: float


class _StubbedDoor(HttpTransport):
    """The stubbed door: records every served call and charges a latency.

    The base constructor is deliberately not run: the door overrides the only
    transport method the client calls, so the inert base state is never read.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, Any]]] = []

    async def invoke(
        self,
        op_id: str,
        params: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        self.calls.append((op_id, dict(params)))
        await asyncio.sleep(LATENCY_S)
        return {
            "ok": True,
            "result": {"value": {"content": [{"type": "text", "text": "done"}]}},
            "meta": {"registry_digest": registry_digest()},
        }


#: A code-mode driver: it answers the door for one program.
CodeModeDriver = Callable[["_StubbedDoor", Mapping[str, Any]], Awaitable[None]]


async def _compose_once(door: _StubbedDoor, request: Mapping[str, Any]) -> None:
    """The code-mode driver per the R001 interface: one ``execution.run``."""
    await door.invoke("execution.run", {"program": request["program"]})


async def _fan_out(door: _StubbedDoor, request: Mapping[str, Any]) -> None:
    """The known-bad driver: one door call per tool, dressed as code mode."""
    for tool in request["tools"]:
        await door.invoke("fleet.call", {"server": "m", "tool": tool, "arguments": {}})


async def measure_code_mode(
    door: _StubbedDoor,
    program: str,
    tools: tuple[str, ...],
    driver: CodeModeDriver,
) -> Measurement:
    """Measure code mode: the driver's door round trips and its wall time.

    Code mode is one door round trip per program. A driver that answers the
    door any other number of times is not code mode and refuses here.
    """
    if not program.strip() or not tools:
        raise BenchmarkRefused("an empty program or tool set measures nothing")
    before = len(door.calls)
    started = time.perf_counter()
    await driver(door, {"program": program, "tools": list(tools)})
    wall_s = time.perf_counter() - started
    round_trips = len(door.calls) - before
    if round_trips != 1:
        raise BenchmarkRefused(
            f"code mode cost {round_trips} door round trips, not one"
        )
    return Measurement(round_trips, wall_s)


async def measure_sequential(door: _StubbedDoor, tools: tuple[str, ...]) -> Measurement:
    """Measure sequential mode: one ``fleet.call`` per tool through the
    production client path, the round trips and the wall time."""
    if not tools:
        raise BenchmarkRefused("an empty tool set measures nothing")
    before = len(door.calls)
    started = time.perf_counter()
    for tool in tools:
        await invoke(
            door,
            "fleet.call",
            {"server": "m", "tool": tool, "arguments": {}},
        )
    wall_s = time.perf_counter() - started
    return Measurement(len(door.calls) - before, wall_s)


async def compare_modes(
    door: _StubbedDoor,
    program: str,
    tools: tuple[str, ...],
    driver: CodeModeDriver = _compose_once,
) -> tuple[Measurement, Measurement]:
    """The comparison: both modes measured over the one stubbed door."""
    # The client's one-time registry load is startup cost, not either mode's
    # cost: a warm client answers both modes, so the benchmark warms it first.
    registry_digest()
    code = await measure_code_mode(door, program, tools, driver)
    sequential = await measure_sequential(door, tools)
    return code, sequential


@pytest.mark.spec("ARBORA-PTE-R007")
async def test_code_mode_is_one_round_trip_and_faster_than_sequential_calls() -> None:
    door = _StubbedDoor()
    code, sequential = await compare_modes(door, PROGRAM, TOOLS)

    # Code mode is one door round trip; sequential mode one per tool call.
    assert code.round_trips == 1
    assert sequential.round_trips == len(TOOLS)
    assert sequential.round_trips == len(TOOLS) * code.round_trips
    # The code-mode call is the interface's one composed call; the sequential
    # calls are the same tools, one per door round trip.
    assert [op for op, _ in door.calls] == ["execution.run"] + ["fleet.call"] * len(
        TOOLS
    )
    # Under the door's fixed latency, one round trip costs less than many.
    assert code.wall_s < sequential.wall_s
    print(
        f"code mode: {code.round_trips} round trip(s), {code.wall_s * 1000:.1f} ms; "
        f"sequential: {sequential.round_trips} round trips, "
        f"{sequential.wall_s * 1000:.1f} ms"
    )

    # Known-bad: a fan-out driver that makes one door call per tool is not
    # code mode; the comparison refuses it.
    fan_out_door = _StubbedDoor()
    with pytest.raises(BenchmarkRefused) as refused:
        await measure_code_mode(fan_out_door, PROGRAM, TOOLS, _fan_out)
    assert "not one" in str(refused.value)
    assert len(fan_out_door.calls) == len(TOOLS)

    # Known-bad: an empty program measures nothing and refuses.
    empty_door = _StubbedDoor()
    with pytest.raises(BenchmarkRefused):
        await compare_modes(empty_door, "", ())
    assert empty_door.calls == []
