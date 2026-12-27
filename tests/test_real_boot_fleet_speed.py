"""120 connectors over real HTTP are callable within seconds of a start.

ARBORA-FLEET-R101.30 and .27: the installed arbora and medulla on a store without packs.
110 healthy connectors, one of them with a pack that the engine refuses and one with a
pack that it cannot project; five that answer too late for a first try, four that do not
listen and one that proves no release. Each group is timed on its own.
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from arbora.semantic_provisioning import TENANT_GRAPH_TYPE
from tests import test_real_boot as real_boot
from tests._engine_watch import EngineWatch, peak_memory_gb
from tests.test_real_boot import (  # noqa: F401
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_external import _boot_root

HEALTHY, SLOW, DEAD, UNPROVEN = 110, 5, 4, 1
#: The healthy connectors whose pack the engine does not take.
BAD_PACKS = ("refused", "failed")
#: Longer than one handshake may take at the start.
SLOW_ANSWER_S = 6.0
#: The caller's own patience: a call to a slow connector takes several of its answers.
CALL_S = 15 * SLOW_ANSWER_S
#: How long the report waits for the pack imports, and what a server without one shows.
IMPORTS_S = 300.0
_NO_PACK = frozenset({"unadmitted", "registered_unpublished", None})
COLD_S, WARM_S, READY_S = 20.0, 5.0, 30.0
#: How many connectors one fixture process serves.
PER_PROCESS = 11


def _module(name: str) -> str:
    """The module of the connector's own distribution ``<name>-mcp``."""
    return f"{name}-mcp".replace("-", "_")


async def _create_tenant_graph(setup: dict[str, Any]) -> None:
    """The releases are recorded in it before arbora makes it at its own start."""
    from medulla import MedullaClient

    connection = real_boot._process_connection(setup["socket_path"], setup["secret"])
    client = await MedullaClient.connect(**connection)
    try:
        await client.tenants.create(real_boot.TENANT_GRAPH, TENANT_GRAPH_TYPE)
    finally:
        await client.close()


class _Fleet:
    """The connectors, already running when arbora starts, as in a deployment."""

    def __init__(self) -> None:
        self.processes: list[subprocess.Popen[Any]] = []
        self.healthy: list[str] = []
        self.slow: list[str] = []
        self.dead: list[str] = []
        self.unproven = ""
        self.site = Path()
        self.watch: EngineWatch | None = None

    def before_serve(self, setup: dict[str, Any]) -> None:
        ports = real_boot._free_ports(HEALTHY + SLOW + DEAD + UNPROVEN)
        names = {port: f"load-{number:03d}" for number, port in enumerate(ports)}
        listed = list(names.values())
        self.healthy = listed[:HEALTHY]
        self.slow = listed[HEALTHY : HEALTHY + SLOW]
        self.dead = listed[HEALTHY + SLOW : -UNPROVEN]
        self.unproven = listed[-1]
        self._install(setup, [*self.healthy, *self.slow])
        packs = dict(zip(self.healthy, BAD_PACKS, strict=False))
        served = {
            name: f"{port}:{name}:{packs.get(name, 'good')}"
            for port, name in names.items()
        }
        self._start_all(served)
        for name in (*self.healthy, *self.slow, self.unproven):
            self._wait_for(int(served[name].split(":")[0]), name)
        self._write(setup["config_dir"] / "mcp_config.json", names)
        self.watch = EngineWatch(
            real_boot._process_connection(setup["socket_path"], setup["secret"])
        )
        self.watch.start()

    def _wait_for(self, port: int, name: str) -> None:
        real_boot._wait(lambda: real_boot._listening(port), timeout=120, what=name)

    def _write(self, config: Path, names: dict[int, str]) -> None:
        entries = {
            name: {
                "url": f"http://127.0.0.1:{port}/mcp",
                "transport": "streamable-http",
            }
            for port, name in names.items()
        }
        config.write_text(json.dumps({"mcpServers": entries}))

    def _start_all(self, served: dict[str, str]) -> None:
        for start in range(0, HEALTHY, PER_PROCESS):
            some = self.healthy[start : start + PER_PROCESS]
            self._start(0.0, [served[name] for name in some], "-m", _module(some[0]))
        slow = [served[name] for name in self.slow]
        self._start(SLOW_ANSWER_S, slow, "-m", _module(self.slow[0]))
        # Run from its file it is no installed distribution, so it proves nothing.
        script = str(Path(__file__).with_name("_boot_fleet.py"))
        bare = served[self.unproven].replace(":good", ":unproven")
        self._start(0.0, [bare], script)

    def _install(self, setup: dict[str, Any], names: list[str]) -> None:
        """Install one distribution for each connector and record its release."""
        root = setup["root"] / "fleet"
        self.site = root / "site"
        self.site.mkdir(parents=True)
        fixtures = tuple(
            ("_boot_fleet.py", _module(name), f"{name}-mcp") for name in names
        )
        wheels = real_boot._build_fixture_wheels(root, fixtures)
        real_boot._install_fixture_wheels(wheels, self.site)
        socket_path = Path(setup["socket_path"])
        asyncio.run(_create_tenant_graph(setup))
        real_boot._record_from_index(socket_path, setup["secret"], wheels)

    def _start(self, delay_s: float, connectors: list[str], *program: str) -> None:
        command = [sys.executable, *program, str(delay_s), *connectors]
        env = {**os.environ, "PYTHONPATH": str(self.site)}
        self.processes.append(subprocess.Popen(command, env=env))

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
        answer = real_boot._post_op(stack, "fleet.call", params, CALL_S)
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


async def _healthy_at(stack: dict[str, Any], path: str, limit_s: float) -> float:
    """Seconds from the process start until the address answers 200."""
    async with httpx.AsyncClient(timeout=5) as client:
        while _started_s(stack) < limit_s:
            try:
                answer = await client.get(f"{stack['base_url']}{path}")
                if answer.status_code == 200:
                    return _started_s(stack)
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
    return float("inf")


def _started_s(stack: dict[str, Any]) -> float:
    """How long ago the running arbora process was started."""
    return time.time() - stack["arbora_started_at"]()


def _proofs(stack: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What arbora's status says about the release of each connector."""
    answer = real_boot._post_op(stack, "fleet.status", {}, CALL_S)
    return _find(answer, "release_proofs") or {}


async def _all_proven(
    stack: dict[str, Any], names: list[str], limit_s: float
) -> dict[str, dict[str, Any]]:
    """Wait until these releases are proven, and return the last status."""
    deadline = time.monotonic() + limit_s
    found = await asyncio.to_thread(_proofs, stack)
    while _unproven(found, names) and time.monotonic() < deadline:
        await asyncio.sleep(1)
        found = await asyncio.to_thread(_proofs, stack)
    return found


def _unproven(found: dict[str, dict[str, Any]], names: list[str]) -> dict[str, Any]:
    """Each of these connectors without a proof, and why."""
    rows = {name: found.get(name, {}) for name in names}
    return {n: r.get("reason") for n, r in rows.items() if r.get("state") != "proven"}


def _print_proofs(found: dict[str, dict[str, Any]], names: list[str]) -> None:
    left = _unproven(found, names)
    rows = [found[name] for name in names if name not in left]
    took = sorted(row["took_ms"] for row in rows) or [0]
    last_s = max((row["after_s"] for row in rows), default=0.0)
    print(
        f"PHASE proof of {len(names)} from {names[0]}: {len(rows)} proven, the last "
        f"{last_s:.1f} s after the process start, median {statistics.median(took):.0f} "
        f"ms, longest {took[-1]} ms, not proven {left}"
    )


async def _report_proofs(stack: dict[str, Any], fleet: _Fleet, limit_s: float) -> None:
    """Print when the last release was proven, how long one took and what stays open."""
    found = await _all_proven(stack, [*fleet.healthy, *fleet.slow], limit_s)
    for group in (fleet.healthy, fleet.slow, [*fleet.dead, fleet.unproven]):
        _print_proofs(found, group)
    assert not _unproven(found, fleet.healthy)


def _packs(stack: dict[str, Any]) -> dict[str, str]:
    """The pack status of each server, as arbora lists it."""
    rows: list[dict[str, Any]] = []
    more: dict[str, Any] = {}
    while True:
        params = {"limit": 100, **more}
        answer = real_boot._post_op(stack, "fleet.servers", params, CALL_S)
        rows += _find(answer, "servers") or []
        cursor = _find(answer, "next_cursor")
        if not cursor:
            return {row["name"]: row["pack"] for row in rows}
        more = {"cursor": cursor}


def _find(value: Any, key: str) -> Any:
    """The first value under ``key`` anywhere in the answer."""
    if not isinstance(value, dict):
        return None
    if key in value:
        return value[key]
    inner = (_find(item, key) for item in value.values())
    return next((item for item in inner if item is not None), None)


async def _report_imports(stack: dict[str, Any], fleet: _Fleet) -> None:
    """Print how many packs are imported, which were refused, and how the engine did.

    The tools need no pack, so this waits a bounded time and requires nothing.
    """
    names = [*fleet.healthy, *fleet.slow]
    deadline = time.monotonic() + IMPORTS_S
    waiting = names
    while waiting and time.monotonic() < deadline:
        await asyncio.sleep(2)
        found = await asyncio.to_thread(_packs, stack)
        waiting = [name for name in names if found.get(name) in _NO_PACK]
    states = Counter(found.get(name, "absent") for name in names)
    print(f"PHASE imports: after {_started_s(stack):.1f} s {dict(states)}")
    assert fleet.watch is not None
    took = fleet.watch.finish()
    peak = peak_memory_gb(stack["socket_path"])
    print(
        f"PHASE engine: {len(took)} reads ({fleet.watch.refused} refused), median "
        f"{statistics.median(took) * 1000:.0f} ms, longest {took[-1]:.2f} s, "
        f"peak memory {peak:.2f} GB"
    )


async def _healthy_fleet(
    stack: dict[str, Any], fleet: _Fleet, start: str
) -> tuple[float, float]:
    """Time one start: seconds until arbora serves, and from then until all answer."""
    serves = asyncio.create_task(_healthy_at(stack, "/health", 240.0))
    ready = asyncio.create_task(_healthy_at(stack, "/health/ready", 240.0))
    left = await _all_answer(stack, fleet.healthy, 240.0)
    callable_s = _started_s(stack)
    assert not left, f"{len(left)} {list(left.items())[:3]}\n{stack['logs']()}"
    served_s, ready_s = await serves, await ready
    print(
        f"PHASE {start} start: serves after {served_s:.1f} s, ready after "
        f"{ready_s:.1f} s, {len(fleet.healthy)} healthy callable after "
        f"{callable_s:.1f} s, {callable_s - served_s:.1f} s after it serves"
    )
    began = time.monotonic()
    assert not await _still_silent(stack, fleet.healthy)
    round_s = time.monotonic() - began
    print(
        f"PHASE {start} start: a later round of all these calls takes {round_s:.1f} s"
    )
    return served_s, callable_s - served_s


@pytest.mark.spec("ARBORA-FLEET-R101.30")
@pytest.mark.spec("ARBORA-FLEET-R101.27")
async def test_the_fleet_is_callable_within_seconds_of_every_start(
    stack: dict[str, Any], fleet: _Fleet
) -> None:
    served_s, cold_s = await _healthy_fleet(stack, fleet, "cold")
    late = await _all_answer(stack, fleet.slow, 120.0)
    print(f"PHASE slow: {len(fleet.slow)} callable after {_started_s(stack):.1f} s")
    assert not late, late
    assert all((await _all_answer(stack, fleet.dead, 1.0)).values())
    # Without a proof "this only reads" is a claim, so the served tool asks (R101.27).
    assert "CONFIRMATION_REQUIRED" in _call(stack, fleet.unproven)
    await _report_proofs(stack, fleet, 120.0)
    await _report_imports(stack, fleet)

    await asyncio.to_thread(stack["restart_arbora"])
    _, warm_s = await _healthy_fleet(stack, fleet, "warm")
    times = (served_s, cold_s, warm_s)
    assert served_s < READY_S and cold_s < COLD_S and warm_s < WARM_S, times
