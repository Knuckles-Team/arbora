"""A scenario driver replays the scenario format through real producers (R019.9)."""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import sandbox, sandbox_driver
from arbora.deployment.sandbox_driver import (
    PRODUCER_ROUTES,
    STREAMS,
    DoorRefusal,
    ScenarioRefusal,
    parse_scenario,
)
from arbora.deployment.sandbox_fleet import load_sandbox_profile, manifest_roles
from arbora.deployment.sandbox_run import (
    SandboxEvent,
    SandboxRun,
    SandboxState,
    SandboxTransitionRefused,
)
from tests.deployment.sandbox_stack import A2A_SKIP, FIXTURE_FLEET_SKIP, SCENARIOS_SKIP

_ROLES = list(manifest_roles())

#: The producer each stream has, as ARBORA-DEPLOY-R019.9 names it.
_PRODUCERS = {
    "events.list": "ARBORA-OPS-R960",
    "fleet.city.presence": "ARBORA-OPS-R915.2",
    "evolution.proposals.list": "ARBORA-OPS-R962",
    "inventory.machines.list": "ARBORA-OPS-R961",
    "fleet.city.activity": "ARBORA-DEPLOY-R019.8",
    "runs.events": "SCION-CONNECTOR-CONTROL-R931.1",
    "fleet.status": "SCION-CONNECTOR-CONTROL-R931.1",
    "work.items.list": "SCION-CONNECTOR-CONTROL-R931.1",
    "ingest.jobs.list": "SCION-CONNECTOR-CONTROL-R931.1",
    "a2a.peer.list": "SCION-CONNECTOR-CONTROL-R931.1",
}


def _scenario() -> dict[str, Any]:
    return {
        "version": 1,
        "id": "outage",
        "title": "Alert fires at the observatory, then resolves",
        "duration_s": 10,
        "steps": [
            {
                "at_s": 0.0,
                "stream": "events.list",
                "entry": {
                    "kind": "alert",
                    "subject": {"role": "observatory"},
                    "state": "firing",
                    "attrs": {"severity": "critical", "name": "disk-full"},
                },
            },
            {
                "at_s": 0.5,
                "stream": "fleet.status",
                "entry": {"subject": {"role": "observatory"}, "state": "degraded"},
            },
            {
                "at_s": 1.0,
                "stream": "fleet.city.activity",
                "entry": {
                    "subject": {"role": "observatory"},
                    "tool": "alerts_list",
                    "arguments": {},
                },
            },
        ],
    }


@pytest.mark.spec("ARBORA-DEPLOY-R019.9")
def test_every_stream_has_one_producer_route() -> None:
    assert set(PRODUCER_ROUTES) == set(STREAMS)
    assert {s: r.producer for s, r in PRODUCER_ROUTES.items()} == _PRODUCERS
    for stream, route in PRODUCER_ROUTES.items():
        assert route.stream == stream
        assert route.verb in {"ask", "write", "act"}
    fixture = [s for s, p in _PRODUCERS.items() if p.startswith("SCION-")]
    for stream in fixture:
        params = PRODUCER_ROUTES[stream].build({}, "fixture-port", _no_door)
        assert params == {
            "server": "fixture-port",
            "tool": "fixture_events",
            "arguments": {},
        }
    assert PRODUCER_ROUTES["fleet.city.activity"].op == "fleet.call"


def _no_door(verb: str, op: str, params: Mapping[str, Any]) -> Any:
    raise AssertionError("no door call expected")


@pytest.mark.spec("ARBORA-DEPLOY-R019.9")
def test_scenario_faults_name_their_json_path() -> None:
    assert parse_scenario(_scenario(), _ROLES).id == "outage"
    faults: list[tuple[str, Any, str]] = [
        ("steps.0.stream", "logs.tail", "$.steps[0].stream"),
        ("steps.1.at_s", 0.52, "$.steps[1].at_s"),
        ("steps.2.at_s", 0.25, "$.steps[2].at_s"),
        ("steps.0.entry.attrs.token", "x", "$.steps[0].entry.attrs.token"),
        ("steps.0.entry.subject.role", "moon-base", "$.steps[0].entry.subject.role"),
        ("steps.0.entry.seq", 4, "$.steps[0].entry.seq"),
        ("colour", "red", "$.colour"),
    ]
    for dotted, value, path in faults:
        document = _scenario()
        *parents, leaf = dotted.split(".")
        target: Any = document
        for part in parents:
            target = target[int(part)] if part.isdigit() else target[part]
        target[leaf] = value
        with pytest.raises(ScenarioRefusal) as refused:
            parse_scenario(document, _ROLES)
        assert refused.value.code == "SCENARIO_INVALID"
        assert str(refused.value).startswith(f"SCENARIO_INVALID: {path}:"), dotted
    many = _scenario()
    many["steps"] = [copy.deepcopy(many["steps"][1]) for _ in range(2001)]
    with pytest.raises(ScenarioRefusal) as too_many:
        parse_scenario(many, _ROLES)
    assert "$.steps[2000]" in str(too_many.value)


class _Door:
    """Records each door call and answers as Arbora would for a served operation."""

    def __init__(self, unserved: frozenset[str] = frozenset()) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.unserved = unserved

    def __call__(self, verb: str, op: str, params: Mapping[str, Any]) -> Any:
        self.calls.append((verb, op, dict(params)))
        if op in self.unserved:
            raise DoorRefusal("OPERATION_REFUSED", f"{op}: NOT_FOUND")
        return {"ok": True}


def _sandbox(tmp_path: Path, state: SandboxState) -> argparse.Namespace:
    """A sandbox directory as ``up`` leaves it: the state file and the run in ``state``."""
    root = tmp_path / "sandbox"
    roles = {e.role: e.server for e in load_sandbox_profile().entries}
    record = {"pid": 1, "mcp_url": "http://127.0.0.1:19101/mcp", "roles": roles}
    run = SandboxRun(root)
    run.apply(SandboxEvent.START)
    if state is SandboxState.RUNNING:
        run.apply(SandboxEvent.READY)
    (root / sandbox.STATE_FILE).write_text(json.dumps(record))
    scenario = tmp_path / "outage.json"
    scenario.write_text(json.dumps(_scenario()))
    return argparse.Namespace(root=str(root), scenario=str(scenario), city_package=None)


def _state(args: argparse.Namespace) -> SandboxState:
    return SandboxRun.resume(Path(args.root)).state


@pytest.mark.spec("ARBORA-DEPLOY-R019.9")
def test_drive_fires_each_step_through_its_producer_only_when_running(
    tmp_path: Path,
) -> None:
    args = _sandbox(tmp_path, SandboxState.RUNNING)
    door = _Door()
    slept: list[float] = []
    report = sandbox.drive_scenario(args, door=lambda url: door, sleep=slept.append)
    assert _state(args) is SandboxState.RUNNING
    assert [step["stream"] for step in report] == [
        "events.list",
        "fleet.status",
        "fleet.city.activity",
    ]
    fired = [c for c in door.calls if c[0] != "find"]
    assert fired[0][:2] == ("act", "messaging.alert")
    assert fired[0][2]["alerts"][0]["labels"]["instance"] == "fixture-observatory"
    assert fired[1] == (
        "act",
        "fleet.call",
        {"server": "fixture-observatory", "tool": "fixture_events", "arguments": {}},
    )
    assert fired[2] == (
        "act",
        "fleet.call",
        {"server": "fixture-observatory", "tool": "alerts_list", "arguments": {}},
    )
    assert slept and all(delay <= 1.0 for delay in slept)

    # A producer this Arbora does not serve refuses before any step fires.
    unserved = _Door(frozenset({"messaging.alert"}))
    with pytest.raises(DoorRefusal) as refused:
        sandbox.drive_scenario(args, door=lambda url: unserved, sleep=slept.append)
    assert refused.value.code == "SANDBOX_PRODUCER_UNAVAILABLE"
    assert all(verb == "find" for verb, _, _ in unserved.calls)
    assert _state(args) is SandboxState.RUNNING


@pytest.mark.spec("ARBORA-DEPLOY-R019.9")
def test_drive_refuses_a_run_that_is_not_running_or_an_absent_role(
    tmp_path: Path,
) -> None:
    args = _sandbox(tmp_path, SandboxState.STARTING)
    with pytest.raises(SandboxTransitionRefused):
        sandbox.drive_scenario(args, door=lambda url: _Door())

    SandboxRun(Path(args.root), SandboxState.STARTING).apply(SandboxEvent.READY)
    record_path = Path(args.root) / sandbox.STATE_FILE
    record = json.loads(record_path.read_text())
    record.update(roles={"bank": "fixture-bank"})
    record_path.write_text(json.dumps(record))
    with pytest.raises(ScenarioRefusal) as absent:
        sandbox.drive_scenario(args, door=lambda url: _Door())
    assert absent.value.code == "SCENARIO_ROLE_ABSENT"
    assert "observatory" in str(absent.value)

    args.scenario = "no-such-scenario"
    with pytest.raises(ScenarioRefusal) as missing:
        sandbox.drive_scenario(args, door=lambda url: _Door())
    assert missing.value.code == "SCENARIO_NOT_FOUND"


@pytest.mark.real_boot
@pytest.mark.timeout(1800)
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="boots the real stack")
@pytest.mark.spec("ARBORA-DEPLOY-R019.9")
@pytest.mark.skip(reason=f"{A2A_SKIP}; {FIXTURE_FLEET_SKIP}; {SCENARIOS_SKIP}")
def test_every_bundled_scenario_drives_real_operations_into_the_city_reads(
    tmp_path: Path,
) -> None:
    """``ARBORA_CITY_PACKAGE`` names the installed arbora-city package directory."""
    from tests.deployment.sandbox_stack import booted_sandbox

    package = Path(os.environ.get("ARBORA_CITY_PACKAGE", "arbora-city-not-installed"))
    bundled = sorted(
        p.stem
        for p in (package / "dist" / "scenarios").glob("*.json")
        if p.stem != "scenario"
    )
    assert bundled, "the city package ships its bundled scenarios"
    root = tmp_path / "sandbox"
    with booted_sandbox(root, sandbox._free_port(), "--fixture-fleet") as (_, summary):
        door = sandbox_driver.LoopbackDoor(str(summary["mcp_url"]))
        for scenario in bundled:
            args = argparse.Namespace(
                root=str(root), scenario=scenario, city_package=str(package)
            )
            report = sandbox.drive_scenario(args)
            assert SandboxRun.resume(root).state is SandboxState.RUNNING
            for stream in {step["stream"] for step in report}:
                assert door("ask", stream, {}), (scenario, stream)
