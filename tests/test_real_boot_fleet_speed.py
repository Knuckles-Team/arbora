"""120 connectors over real HTTP are callable within seconds of a start.

ARBORA-FLEET-R101.22: the installed arbora and medulla on an empty store, 110 healthy
connectors, five that do not listen and five that answer too late for a first try. No
connector proves a release and no pack was ever imported.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests import test_real_boot as real_boot
from tests.test_real_boot import (  # noqa: F401
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_external import _boot_root

HEALTHY, SLOW, DEAD = 110, 5, 5
#: Longer than one handshake may take at the start.
SLOW_ANSWER_S = 2.5
COLD_S, WARM_S, READY_S = 20.0, 5.0, 30.0
#: How many connectors one fixture process serves.
PER_PROCESS = 11


class _Fleet:
    """The connectors, already running when arbora starts, as in a deployment."""

    def __init__(self) -> None:
        self.processes: list[subprocess.Popen[Any]] = []
        self.healthy: list[str] = []
        self.slow: list[str] = []
        self.dead: list[str] = []

    def before_serve(self, setup: dict[str, Any]) -> None:
        ports = real_boot._free_ports(HEALTHY + SLOW + DEAD)
        healthy, slow = ports[:HEALTHY], ports[HEALTHY : HEALTHY + SLOW]
        names = {port: f"load-{number:03d}" for number, port in enumerate(ports)}
        self.healthy = [names[port] for port in healthy]
        self.slow = [names[port] for port in slow]
        self.dead = [names[port] for port in ports[HEALTHY + SLOW :]]
        for start in range(0, HEALTHY, PER_PROCESS):
            self._start(0.0, healthy[start : start + PER_PROCESS])
        self._start(SLOW_ANSWER_S, slow)
        for port in (*healthy, *slow):
            real_boot._wait(
                lambda port=port: real_boot._listening(port),
                timeout=120,
                what=names[port],
            )
        entries = {
            name: {
                "url": f"http://127.0.0.1:{port}/mcp",
                "transport": "streamable-http",
            }
            for port, name in names.items()
        }
        config: Path = setup["config_dir"] / "mcp_config.json"
        config.write_text(json.dumps({"mcpServers": entries}))

    def _start(self, delay_s: float, ports: Any) -> None:
        script = Path(__file__).with_name("_boot_fleet.py")
        self.processes.append(
            subprocess.Popen(
                [sys.executable, str(script), str(delay_s), *map(str, ports)]
            )
        )

    def stop(self) -> None:
        for process in self.processes:
            real_boot._kill(process)


@pytest.fixture(scope="module")
def fleet() -> Iterator[_Fleet]:
    fleet = _Fleet()
    try:
        yield fleet
    finally:
        fleet.stop()


@pytest.fixture(scope="module")
def stack(fleet: _Fleet) -> Iterator[dict[str, Any]]:
    with _booted_stack(
        extra_token_roles=("fleet:control",),
        private_root=_boot_root(),
        before_serve=fleet.before_serve,
        empty_store=True,
    ) as booted:
        yield booted


def _call(stack: dict[str, Any], server: str) -> str:
    """One read through arbora's door; the empty text means that it answered."""
    params = {"server": server, "tool": "item_0_read", "arguments": {"name": server}}
    try:
        answer = real_boot._post_op(stack, "fleet.call", params)
    except (AssertionError, httpx.HTTPError) as error:  # not listening yet
        return f"{type(error).__name__}: {error}"
    return "" if answer.get("ok") and server in json.dumps(answer) else str(answer)


async def _still_silent(stack: dict[str, Any], names: list[str]) -> dict[str, str]:
    """Call every named connector once; what each that did not answer says."""
    slots = asyncio.Semaphore(16)

    async def call(name: str) -> str:
        async with slots:
            return await asyncio.to_thread(_call, stack, name)

    found = await asyncio.gather(*(call(name) for name in names))
    return {name: why for name, why in zip(names, found, strict=True) if why}


async def _all_answer(
    stack: dict[str, Any], names: list[str], limit_s: float
) -> dict[str, str]:
    """Call every connector until all answered; what each still says at the limit."""
    left = dict.fromkeys(names, "never asked")
    deadline = time.monotonic() + limit_s
    while left and time.monotonic() < deadline:
        # One connector tells whether arbora serves at all; then all are called.
        first = next(iter(left))
        said = await _still_silent(stack, [first])
        left = {**left, **said} if said else await _still_silent(stack, list(left))
        await asyncio.sleep(0.2)
    return left


async def _ready(stack: dict[str, Any], limit_s: float) -> float:
    """Seconds from the process start until ``/health/ready`` answers 200."""
    async with httpx.AsyncClient(timeout=5) as client:
        while _started_s(stack) < limit_s:
            try:
                answer = await client.get(f"{stack['base_url']}/health/ready")
                if answer.status_code == 200:
                    return _started_s(stack)
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
    return float("inf")


def _started_s(stack: dict[str, Any]) -> float:
    """How long ago the running arbora process was started."""
    return time.time() - stack["arbora_started_at"]()


@pytest.mark.spec("ARBORA-FLEET-R101.22")
async def test_the_fleet_is_callable_within_seconds_of_every_start(
    stack: dict[str, Any], fleet: _Fleet
) -> None:
    until_ready = asyncio.create_task(_ready(stack, 240.0))
    left = await _all_answer(stack, fleet.healthy, 240.0)
    cold = _started_s(stack)
    called = len(fleet.healthy) - len(left)
    print(f"PHASE cold start: {called} callable after {cold:.1f} s")
    assert not left, f"{len(left)} {list(left.items())[:3]}\n{stack['logs']()}"
    ready = await until_ready
    print(f"PHASE cold start: ready after {ready:.1f} s")
    late = await _all_answer(stack, fleet.slow, 60.0)
    assert not late, late
    assert all((await _all_answer(stack, fleet.dead, 1.0)).values())

    await asyncio.to_thread(stack["restart_arbora"])
    left = await _all_answer(stack, fleet.healthy, 120.0)
    warm = _started_s(stack)
    called = len(fleet.healthy) - len(left)
    print(f"PHASE warm start: {called} callable after {warm:.1f} s")
    assert not left, f"{len(left)} {list(left.items())[:3]}\n{stack['logs']()}"
    assert ready < READY_S and cold < COLD_S and warm < WARM_S, (ready, cold, warm)
