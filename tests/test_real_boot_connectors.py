"""The release gate: real connectors stay served through every kind of restart.

ARBORA-RELEASE-R003.11: the installed arbora and medulla wheels, four real connectors,
each in its own environment as a deployment runs it, and one external MCP server. A
connector comes from the package index. ``ARBORA_GATE_WHEELS`` names a directory with
candidate wheels; a connector with a wheel there runs from it, and its release is
recorded like the one of a fixture.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from tests import test_real_boot as real_boot
from tests.fleet.external_support import mcp_app, serve
from tests.test_real_boot import (  # noqa: F401
    _booted_stack,
    _mcp_session,
    pytestmark,
)
from tests.test_real_boot_external import (
    _boot_root,
    _intent,
    _manage,
    _payload,
    _registry_bound,
    _servers,
    _tiny_server,
)


class Connector(NamedTuple):
    """One published connector: its distribution, its command and its address setting."""

    distribution: str
    command: str
    address: str


#: Each release of them names its source commit and serves ``connector://release``:
#: arbora serves no connector whose release it can not prove (ARBORA-HOST-R037.3).
CONNECTORS = (
    Connector("gramps-mcp", "gramps-mcp", "GRAMPS_URL"),
    Connector("vaultwarden-mcp", "vaultwarden-mcp", "VAULTWARDEN_URL"),
    Connector("mattermost-mcp", "mattermost-mcp", "MATTERMOST_URL"),
    Connector("dockerhub-api", "dockerhub-mcp", "DOCKERHUB_URL"),
)
NAMES = {connector.distribution for connector in CONNECTORS}
#: Connector imports in one hour while a rollout runs.
GROUP = 20
#: A read that the connector answers itself, with no remote system.
READ = ("dockerhub-api", "hub_admin_rate_limit")
EXTERNAL = "tiny-external"
RECEIPT_AGE = "ARBORA_MCP_RESOURCES_RECEIPT_MAX_AGE_MS"
SHORT_AGE_MS = 20_000
SERVED_WITHIN_S = 900.0


def _candidate_wheels() -> dict[str, Path]:
    directory = os.environ.get("ARBORA_GATE_WHEELS", "")
    found = sorted(Path(directory).glob("*.whl")) if directory else []
    names = {wheel.name.split("-")[0].replace("_", "-"): wheel for wheel in found}
    return {name: wheel for name, wheel in names.items() if name in NAMES}


def _install(connector: Connector, root: Path, wheel: Path | None) -> Path:
    """Install one connector into its own environment and return its command."""
    home = root / "connectors" / connector.distribution
    source = os.environ.get("ARBORA_GATE_WHEELS", "")
    links = ["--find-links", source] if source else []
    for command in (
        ["uv", "venv", "--quiet", str(home)],
        ["uv", "pip", "install", "--quiet", "--python", str(home / "bin" / "python")]
        + [*links, str(wheel or connector.distribution)],
    ):
        subprocess.run(command, check=True, timeout=600)
    return home / "bin" / connector.command


def _manifest(names: Any) -> str:
    rows = "".join(
        f"      - url: https://github.com/Knuckles-Team/{name}.git\n"
        for name in sorted(names)
    )
    return f"subdirectories:\n  connectors:\n    repositories:\n{rows}"


class _Fleet:
    """The real connectors of one booted stack, and the files that name them."""

    def __init__(self) -> None:
        self.processes: list[subprocess.Popen[Any]] = []
        self.env: dict[str, str] = {}
        self.manifest = Path()
        #: Where the external server answers.
        self.external = ""

    def before_serve(self, setup: dict[str, Any]) -> None:
        self.env = setup["env"]
        config: Path = setup["config_dir"]
        self.manifest = config / "workspace.yml"
        self.manifest.write_text(_manifest(NAMES))
        wheels = _candidate_wheels()
        ports = real_boot._free_ports(len(CONNECTORS))
        # The operator names its private address here, and so confirms it.
        address: dict[str, Any] = {
            "url": f"{self.external}/mcp",
            "transport": "streamable-http",
        }
        address |= {"kind": "external", "allowed_private_hosts": ["127.0.0.1"]}
        entries: dict[str, Any] = {EXTERNAL: address}
        for connector, port in zip(CONNECTORS, ports, strict=True):
            name = connector.distribution
            command = _install(connector, setup["root"], wheels.get(name))
            self._start(command, port, connector, setup["root"])
            entries[name] = {
                "url": f"http://127.0.0.1:{port}/mcp",
                "transport": "streamable-http",
                "package": name,
            }
        if wheels:
            index = real_boot._FixtureIndex(wheels)
            with index.serving():
                asyncio.run(
                    real_boot._record_fixture_releases(
                        Path(setup["socket_path"]), setup["secret"], wheels, index.url
                    )
                )
        _merge(config / "mcp_config.json", "mcpServers", entries)
        _admit_imports(config / "action_policy.json")

    def _start(self, command: Path, port: int, item: Connector, root: Path) -> None:
        arguments = ["--transport", "streamable-http", "--host", "127.0.0.1"]
        log = (root / f"{item.distribution}.log").open("wb")
        self.processes.append(
            subprocess.Popen(
                [str(command), *arguments, "--port", str(port), "--auth-type", "none"],
                env={
                    "HOME": str(root),
                    "PATH": os.environ["PATH"],
                    # No remote system: the gate reads what the connector knows itself.
                    item.address: "http://127.0.0.1:9",
                },
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        )
        real_boot._wait(
            lambda: real_boot._listening(port), timeout=120, what=item.distribution
        )

    def stop(self) -> None:
        for process in self.processes:
            real_boot._terminate(process)


def _merge(path: Path, key: str, entries: dict[str, Any]) -> None:
    document = json.loads(path.read_text())
    document[key].update(entries)
    path.write_text(json.dumps(document))


def _import_rule(target: str, until: datetime) -> dict[str, Any]:
    """The rule of a rollout: groups of 20 in an hour, until the end of the window."""
    return {
        "kind": "connector_pack_import",
        "target": target,
        "tier": "auto_notify",
        "blast_radius": {"max_targets": GROUP, "window_s": 3600},
        "until": until.isoformat(),
    }


def _admit_imports(path: Path) -> None:
    """The operator admits each connector by its name; no rule names every target."""
    policy = json.loads(path.read_text())
    policy["rules"] = [
        _import_rule(name, datetime.now(UTC) + timedelta(hours=8))
        for name in sorted(NAMES)
    ] + policy["rules"]
    path.write_text(json.dumps(policy))


@pytest.fixture(scope="module")
def fleet() -> Iterator[_Fleet]:
    fleet = _Fleet()
    with serve(mcp_app(_tiny_server([]))) as fleet.external:
        try:
            yield fleet
        finally:
            fleet.stop()


@pytest.fixture(scope="module")
def stack(fleet: _Fleet) -> Iterator[dict[str, Any]]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real_boot, "BOOT_TIMEOUT_S", 480.0)
        with _booted_stack(
            extra_token_roles=("fleet:control", "mcp:admin", "mcp:discover"),
            private_root=_boot_root(),
            before_serve=fleet.before_serve,
        ) as booted:
            asyncio.run(_registry_bound(booted))
            yield booted


@contextmanager
def _explained(stack: dict[str, Any]) -> Iterator[None]:
    """Say with each failure whether arbora still runs, its exit code and its last lines."""
    try:
        yield
    except BaseException:
        code = stack["arbora_exit"]()
        state = "still runs" if code is None else f"ended with exit code {code}"
        lines = [x for x in stack["logs"]().splitlines() if "HTTP/1.1" not in x]
        print(f"PHASE failed: arbora {state}, host load {os.getloadavg()[0]:.0f}")
        print("\n".join(lines[-60:]))
        raise


async def _read(stack: dict[str, Any], op: str, params: dict[str, Any]) -> Any:
    """One read operation over HTTP, as the signed-in operator."""
    answer = await asyncio.to_thread(real_boot._post_op, stack, op, params)
    assert answer.get("ok") is True, f"{op}: {answer}"
    return _payload(answer)


async def _states(stack: dict[str, Any]) -> dict[str, str]:
    census = {"summary": True, "limit": 100}
    rows = (await _read(stack, "fleet.catalog.list", census))["servers"]
    return {row["server"]: str(row["pack_status"]) for row in rows}


async def _all_served(stack: dict[str, Any], step: str) -> None:
    began = time.monotonic()
    deadline = began + SERVED_WITHIN_S
    states: dict[str, str] = {}
    while time.monotonic() < deadline:
        states = await _states(stack)
        if all(states.get(name) == "served" for name in NAMES):
            took, load = time.monotonic() - began, os.getloadavg()[0]
            print(f"PHASE {step}: served after {took:.0f} s, host load {load:.0f}")
            return
        await asyncio.sleep(5.0)
    missing = {name: states.get(name, "absent") for name in NAMES}
    status = await _read(stack, "fleet.status", {})
    raise AssertionError(
        f"{step}: {missing}\n{json.dumps(status.get('fleet_onboarding'), default=str)}"
        f"\n{stack['logs']()}"
    )


async def _code(client: Any, server: str, tool: str, **arguments: str) -> Any:
    """How a call ends: the code of its refusal, or nothing."""
    order = {"server": server, "tool": tool, "arguments": arguments}
    answer = await _intent(client, "act", "fleet.call", order)
    return (answer.get("error") or {}).get("code")


async def _reads(stack: dict[str, Any], step: str) -> None:
    """One read of a real connector and one of the external server succeed."""
    async with await _mcp_session(stack) as client:
        ends = [await _code(client, *READ)]
        ends.append(await _code(client, EXTERNAL, "read_note", key="a"))
        assert ends == [None, None], f"{step}\n{stack['logs']()}"


async def _admit_external(stack: dict[str, Any]) -> None:
    """The operator admits it once with the call that its row shows; until then it asks."""
    async with await _mcp_session(stack) as client:
        row = (await _servers(client))[EXTERNAL]
        assert (row["class"], row["reachable"]) == ("external", True), row
        first = await _code(client, EXTERNAL, "read_note", key="a")
        assert first == "APPROVAL_REQUIRED"
        admission = {
            "name": EXTERNAL,
            "definitions_digest": row["admit"]["params"]["definitions_digest"],
            "effects": {"read_note": "read", "write_note": "write"},
        }
        admitted = await _manage(stack, "fleet.server.admit", admission)
        assert admitted["ok"] is True, json.dumps(admitted)


@pytest.mark.spec("ARBORA-RELEASE-R003.11", "ARBORA-FLEET-R101.18")
async def test_every_connector_stays_served_through_every_restart(
    stack: dict[str, Any], fleet: _Fleet
) -> None:
    async def check(step: str) -> None:
        await _registry_bound(stack)
        await _all_served(stack, step)
        await _reads(stack, step)

    async def restart(step: str, **how: Any) -> None:
        await asyncio.to_thread(stack["restart_arbora"], **how)
        await check(step)

    with _explained(stack):
        await _all_served(stack, "first start")
        await _admit_external(stack)
        await check("first start")
        await restart("restart at once")

        fleet.env[RECEIPT_AGE] = str(SHORT_AGE_MS)
        await asyncio.sleep(SHORT_AGE_MS / 1000 + 5)
        await restart("restart with an expired receipt")
        del fleet.env[RECEIPT_AGE]

        await restart("restart after SIGKILL", stop=real_boot._kill)

        fleet.manifest.write_text(_manifest(sorted(NAMES)[:1]))
        await restart("start with an old manifest")
        fleet.manifest.write_text(_manifest(NAMES))
        await restart("start with the right manifest")


@pytest.mark.spec("ARBORA-IDENTITY-R019.10")
def test_the_import_window_holds_the_next_group(
    stack: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real ledger ends a group at 20 connectors, and the rule ends by itself."""
    from arbora.access.action_policy import ActionPolicy, ActionRequest
    from arbora.core.settings import RuntimeConfig
    from arbora.mcp_server.action_approval_binding import one_shot_action_policies
    from arbora.security.session import use_session

    session, engine = real_boot._process_engine(stack, monkeypatch)
    ports = one_shot_action_policies(session, engine.pool, RuntimeConfig()).ports
    now = datetime.now(UTC)

    def decide(until: datetime, count: int) -> list[Any]:
        path = tmp_path / "policy.json"
        cap = {"max_targets": 3, "window_s": 3600}
        defaults = {"tier": "approval_required", "blast_radius": cap}
        rules = [_import_rule("window-*", until)]
        path.write_text(json.dumps({"defaults": defaults, "rules": rules}))
        policy = ActionPolicy(engine=engine, policy_path=path, ports=ports)
        with use_session(session):
            return [
                policy.decide(
                    ActionRequest(
                        kind="connector_pack_import",
                        target=f"window-{number}",
                        params={"tenant_id": real_boot.TENANT},
                        source="arbora",
                        reason="the window of a rollout",
                        actor_id=real_boot.PROCESS_SUBJECT,
                    )
                )
                for number in range(count)
            ]

    decisions = decide(now + timedelta(hours=1), GROUP + 1)
    kinds = [found.decision for found in decisions]
    first_held = kinds.index("queue_approval")
    # The connectors of this stack already spent a part of the same group.
    assert GROUP - len(NAMES) - 2 <= first_held <= GROUP, decisions
    assert "blast-radius cap (20 targets" in decisions[first_held].reason
    assert set(kinds[first_held:]) == {"queue_approval"}
    assert decide(now, 1)[0].tier == "approval_required"
