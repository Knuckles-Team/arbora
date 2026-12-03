"""The local no-auth sandbox command (ARBORA-DEPLOY-R019, ARBORA-IDENTITY-R004.10).

``arbora-sandbox up`` starts the engine in explicit no-auth mode on loopback with
a fresh store, mints the declared sandbox principals, optionally starts a fleet
profile's connectors on loopback (R019.12) and holds until stopped.
``arbora-sandbox down`` stops it and deletes the store, which ends every
principal, then proves nothing of the sandbox remains (R019.10). The run is the
explicit ``SandboxRun`` machine of R019.6. The principals are admitted by the engine from the ``sandbox`` field
of the no-auth envelope; nothing here writes a credential.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from arbora.core.environment import inherited_environment
from arbora.deployment.sandbox_fleet import (
    SandboxFleetProfile,
    SandboxProfileError,
    load_sandbox_profile,
    render_mcp_config,
)
from arbora.deployment.sandbox_run import (
    SandboxEvent,
    SandboxState,
    SandboxTransitionRefused,
    transition,
)
from arbora.identity.sandbox_principal import (
    ROLES,
    SANDBOX_TENANTS,
    SandboxPrincipalRefusal,
    mint_sandbox_principals,
)

LOOPBACK = "127.0.0.1"
STATE_FILE = "sandbox.json"
#: The explicit no-auth mode of the serving process and of the web UI co-service.
NO_AUTH_MODE = "none"
#: The web UI co-service's own listener; never the serving process's port.
DEFAULT_WEBUI_PORT = 8080
#: The served MCP path a game host calls (ARBORA-DEPLOY-R019.13).
MCP_PATH = "/mcp"
#: How long ``up`` waits for each fleet connector to list its tools.
FLEET_READY_TIMEOUT_S = 240.0
#: How long ``down`` waits for a process to exit before it is killed.
STOP_GRACE_S = 10.0
#: The only operator variables a fleet connector inherits: where to find the
#: launcher, its cache and a home. Nothing that can carry a credential.
_CONNECTOR_ENV_NAMES = frozenset({"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER"})
_CONNECTOR_ENV_PREFIXES = ("UV_", "XDG_")


def _root(override: str | None) -> Path:
    if override:
        return Path(override)
    import platformdirs

    return (
        Path(platformdirs.user_runtime_dir("arbora", ensure_exists=False)) / "sandbox"
    )


@dataclass(frozen=True, slots=True)
class Launch:
    """One process the sandbox starts: the full environment, a working directory and a log."""

    command: Sequence[str]
    environment: Mapping[str, str]
    log: Path
    cwd: Path | None = None


#: Starts one process and returns its PID. Tests inject a recorder.
Launcher = Callable[[Launch], int]
#: Stops one process by PID. Tests inject a recorder.
Terminator = Callable[[int], None]
#: Lists each named loopback MCP URL's tools: the count, or the error it raised.
Prober = Callable[[Mapping[str, str], float], Mapping[str, int | BaseException]]


class LocalEngine(Protocol):
    """The local engine a sandbox runs on, composed by the process that starts it.

    ``ensure`` starts (or reuses) the engine on ``port`` over ``persist_dir`` and returns its
    endpoint, which carries ``address``; ``stand_down`` stops the engine at ``address``.
    """

    def ensure(
        self, port: int, persist_dir: Path, extra_args: Sequence[str]
    ) -> Any: ...

    def stand_down(self, address: str) -> None: ...


def _launch(launch: Launch) -> int:
    """Start one process in its own session, output to its log, and return its PID."""
    launch.log.parent.mkdir(parents=True, exist_ok=True)
    with launch.log.open("ab") as output:
        process = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argv, no shell
            list(launch.command),
            env=dict(launch.environment),
            cwd=launch.cwd,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return process.pid


def _alive(pid: int) -> bool:
    """Whether ``pid`` still runs; a finished child of this process is reaped."""
    if pid <= 0:
        return False
    with contextlib.suppress(ChildProcessError):
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _signal_group(pid: int, sig: signal.Signals) -> None:
    """Signal the process group ``pid`` leads (it started its own session) and ``pid``."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, sig)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, sig)


def _gone_within(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    return not _alive(pid)


def _stop_process(pid: int) -> None:
    """Stop ``pid`` and its group: terminate, then kill what outlives the grace."""
    _signal_group(pid, signal.SIGTERM)
    if not _gone_within(pid, STOP_GRACE_S):
        _signal_group(pid, signal.SIGKILL)
        _gone_within(pid, STOP_GRACE_S)


def _listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((LOOPBACK, port)) == 0


def serving_command(serving_port: int) -> list[str]:
    """The serving process, bound to loopback. The web UI is its co-service."""
    return [
        sys.executable,
        "-c",
        "from arbora.console import main; main()",
        "--transport",
        "streamable-http",
        "--host",
        LOOPBACK,
        "--port",
        str(serving_port),
    ]


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="arbora-sandbox")
    parser.add_argument("--root", help="the sandbox state directory")
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("up", help="start the sandbox and hold until stopped")
    up.add_argument("--principal", choices=ROLES, default="operator")
    up.add_argument(
        "--second-tenant-principal",
        choices=ROLES,
        help=f"also mint a principal in {SANDBOX_TENANTS[1]} with this role",
    )
    up.add_argument(
        "--port",
        type=int,
        default=0,
        help="serving process (MCP) loopback port (a free port by default)",
    )
    up.add_argument("--engine-port", type=int, default=0, help="engine loopback port")
    up.add_argument(
        "--webui-port",
        type=int,
        default=DEFAULT_WEBUI_PORT,
        help="web UI co-service loopback port",
    )
    up.add_argument(
        "--store", help="reuse this store directory (kept by down); fresh by default"
    )
    up.add_argument(
        "--fleet", help="start and onboard this sandbox fleet profile's connectors"
    )
    commands.add_parser("down", help="stop the sandbox and delete its store")
    return parser.parse_args(argv)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind((LOOPBACK, 0))
        return int(probe.getsockname()[1])


def render_sandbox(
    *,
    engine_port: int,
    webui_port: int = DEFAULT_WEBUI_PORT,
    bind_host: str = LOOPBACK,
) -> dict[str, Any]:
    """The sandbox environment and listeners, rendered without starting anything.

    ARBORA-DEPLOY-R019, R019.1: the serving process and the web UI co-service
    both run in the explicit no-auth mode, and every listener is loopback. A
    non-loopback bind refuses before anything is rendered.
    """
    from arbora.identity.sandbox_principal import is_loopback_host

    if not is_loopback_host(bind_host):
        raise SandboxPrincipalRefusal(
            "SANDBOX_PRINCIPAL_NOT_LOOPBACK",
            "the sandbox listener must be a literal loopback address",
        )
    return {
        "environment": {
            "ARBORA_AUTH_MODE": NO_AUTH_MODE,
            "WEBUI_AUTH_MODE": NO_AUTH_MODE,
            "ENABLE_WEB_UI": "true",
            "ARBORA_WEBUI_PORT": str(webui_port),
            "GRAPH_SERVICE_ENDPOINTS": f"tcp://{bind_host}:{engine_port}",
        },
        "listeners": {
            "engine": f"{bind_host}:{engine_port}",
            "webui": f"{bind_host}:{webui_port}",
        },
        "co_services": ["webui"],
    }


def resolve_engine(pinned: str | None = None, installed: str | None = None) -> str:
    """The engine version the sandbox starts: the one the package pins, or a refusal.

    ARBORA-DEPLOY-R019.2: the pin is read from the installed package metadata
    (the exact ``medulla==X`` requirement). An available engine that differs
    refuses ``SANDBOX_ENGINE_VERSION_MISMATCH`` naming both versions; a
    different engine is never started silently.
    """
    from importlib import metadata

    if pinned is None:
        requirement = next(
            (
                r
                for r in metadata.requires("arbora") or ()
                if r.split(";")[0].replace(" ", "").startswith("medulla==")
            ),
            "",
        )
        pinned = requirement.split(";")[0].replace(" ", "").removeprefix("medulla==")
    if installed is None:
        installed = metadata.version("medulla")
    if not pinned or installed != pinned:
        raise SandboxPrincipalRefusal(
            "SANDBOX_ENGINE_VERSION_MISMATCH",
            f"the engine is {installed}, the lock pins {pinned or 'none'}",
        )
    return pinned


def connector_environment(engine_endpoint: str) -> dict[str, str]:
    """A fleet connector's whole environment: the launcher basics and the sandbox engine."""
    inherited = inherited_environment()
    kept = {
        name: value
        for name, value in inherited.items()
        if name in _CONNECTOR_ENV_NAMES or name.startswith(_CONNECTOR_ENV_PREFIXES)
    }
    return {**kept, "GRAPH_SERVICE_ENDPOINTS": engine_endpoint}


def _probe_tools(
    urls: Mapping[str, str], timeout: float
) -> Mapping[str, int | BaseException]:
    """List each URL's tools until it answers or ``timeout`` passes."""

    async def one(url: str) -> int:
        from fastmcp import Client

        deadline = time.monotonic() + timeout
        while True:
            try:
                # release-gate: covered by arbora.fleet.onboarding.FleetOnboarding._admit_release
                async with Client(url, timeout=30) as client:
                    return len(await client.list_tools())
            except Exception:
                if time.monotonic() >= deadline:
                    raise
                await asyncio.sleep(1.0)

    async def every() -> list[int | BaseException]:
        return await asyncio.gather(
            *(one(url) for url in urls.values()), return_exceptions=True
        )

    return dict(zip(urls, asyncio.run(every()), strict=True))


def start_fleet(
    profile: SandboxFleetProfile,
    *,
    root: Path,
    engine_endpoint: str,
    launcher: Launcher,
    prober: Prober,
    record: Callable[[int, int], None],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Start each launchable connector on loopback and wait until it lists its tools.

    ARBORA-DEPLOY-R019.12: every connector is reported with its state and tool
    count; one that fails to start or list is reported, never fatal. Returns
    the report and the loopback URL of each ready connector.
    """
    environment = connector_environment(engine_endpoint)
    work = root / "connectors"
    urls: dict[str, str] = {}
    for launch in profile.launches:
        port = _free_port()
        (work / launch.name).mkdir(parents=True, exist_ok=True)
        pid = launcher(
            Launch(
                launch.command(port),
                environment,
                cwd=work / launch.name,
                log=root / "logs" / f"{launch.name}.log",
            )
        )
        record(pid, port)
        urls[launch.name] = f"http://{LOOPBACK}:{port}{MCP_PATH}"
    listed = prober(urls, FLEET_READY_TIMEOUT_S) if urls else {}
    report: list[dict[str, Any]] = []
    ready: dict[str, str] = {}
    for name in sorted(profile.connectors):
        result = listed.get(name)
        if name not in urls:
            report.append(
                {"name": name, "state": "failed", "tools": 0, "error": "not_launchable"}
            )
        elif isinstance(result, int):
            report.append(
                {"name": name, "state": "ready", "tools": result, "url": urls[name]}
            )
            ready[name] = urls[name]
        else:
            error = type(result).__name__ if result is not None else "NoAnswer"
            report.append({"name": name, "state": "failed", "tools": 0, "error": error})
    return report, ready


class _Run:
    """The run state file: one record, rewritten on each machine edge (R019.6)."""

    def __init__(self, root: Path, record: dict[str, Any]) -> None:
        self.path = root / STATE_FILE
        self.record = record

    @property
    def state(self) -> SandboxState:
        return SandboxState(self.record.get("state", SandboxState.IDLE.value))

    def apply(self, event: SandboxEvent) -> None:
        self.record["state"] = transition(self.state, event).value
        self.save()

    def save(self) -> None:
        self.path.write_text(json.dumps(self.record))


def up(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    hold: bool = True,
    launcher: Launcher = _launch,
    prober: Prober = _probe_tools,
) -> dict[str, Any]:
    """Start the engine, the fleet profile's connectors, the serving process and its web UI.

    ARBORA-DEPLOY-R019: the serving process starts in the rendered no-auth
    environment on loopback with the web UI co-service enabled. Every PID and
    port is recorded so ``down`` stops exactly those and proves it. The run
    moves ``idle -> starting -> running``; a failed start moves to ``failed``
    and is torn down before the refusal is raised. The summary names no secret.
    """
    resolve_engine()
    profile = (
        load_sandbox_profile(name=args.fleet) if getattr(args, "fleet", None) else None
    )
    root = _root(args.root)
    if (root / STATE_FILE).exists():
        raise SandboxPrincipalRefusal(
            "SANDBOX_PRINCIPAL_DUPLICATE", "a sandbox is already up; run down first"
        )
    pairs = [(args.principal, SANDBOX_TENANTS[0])]
    if args.second_tenant_principal:
        pairs.append((args.second_tenant_principal, SANDBOX_TENANTS[1]))
    principals = mint_sandbox_principals(pairs, profile="sandbox", bind_host=LOOPBACK)
    root.mkdir(parents=True, exist_ok=True)
    named_store = getattr(args, "store", None)
    run = _Run(root, {"pid": os.getpid(), "processes": [], "ports": []})
    run.apply(SandboxEvent.START)
    try:
        summary = _start(
            args, engine, run, root, named_store, profile, launcher, prober
        )
    except BaseException:
        run.apply(SandboxEvent.FAIL)
        with contextlib.suppress(Exception):
            teardown(root, engine, run)
        raise
    summary["principals"] = [
        {"principal": p.principal, "tenant": p.tenant, "role": p.role}
        for p in principals
    ]
    run.apply(SandboxEvent.READY)
    summary["state"] = run.state.value
    print(json.dumps(summary), flush=True)
    if hold:
        _hold()
        down(args, engine)
    return summary


def _start(
    args: argparse.Namespace,
    engine: LocalEngine,
    run: _Run,
    root: Path,
    named_store: str | None,
    profile: SandboxFleetProfile | None,
    launcher: Launcher,
    prober: Prober,
) -> dict[str, Any]:
    store = (
        Path(named_store)
        if named_store
        else Path(tempfile.mkdtemp(prefix="store-", dir=root))
    )
    store.mkdir(parents=True, exist_ok=True)
    run.record.update({"store": str(store), "store_owned": not named_store})
    run.save()
    engine_port = getattr(args, "engine_port", 0) or _free_port()
    serving_port = getattr(args, "port", 0) or _free_port()
    webui_port = getattr(args, "webui_port", DEFAULT_WEBUI_PORT)
    config_dir = root / "config"
    rendered = render_sandbox(engine_port=engine_port, webui_port=webui_port)
    # The serving process reads the sandbox's own configuration, never the
    # operator's (ARBORA-DEPLOY-R019.12).
    rendered["environment"]["ARBORA_CONFIG_DIR"] = str(config_dir)
    endpoint = engine.ensure(engine_port, store, ("--auth-mode", "none"))
    run.record.update({"address": endpoint.address, "engine_port": engine_port})
    run.save()

    def record(pid: int, port: int) -> None:
        run.record["processes"].append(pid)
        run.record["ports"].append(port)
        run.save()

    fleet: list[dict[str, Any]] = []
    ready: dict[str, str] = {}
    if profile is not None:
        fleet, ready = start_fleet(
            profile,
            root=root,
            engine_endpoint=rendered["environment"]["GRAPH_SERVICE_ENDPOINTS"],
            launcher=launcher,
            prober=prober,
            record=record,
        )
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "mcp_config.json").write_text(
        json.dumps(render_mcp_config(ready), indent=2)
    )
    serving_pid = launcher(
        Launch(
            serving_command(serving_port),
            {**inherited_environment(), **rendered["environment"]},
            log=root / "logs" / "arbora.log",
        )
    )
    record(serving_pid, serving_port)
    run.record["ports"].append(webui_port)
    run.save()
    return {
        "address": endpoint.address,
        "serving": f"{LOOPBACK}:{serving_port}",
        "mcp_url": f"http://{LOOPBACK}:{serving_port}{MCP_PATH}",
        "webui": rendered["listeners"]["webui"],
        "store": str(store),
        "environment": rendered["environment"],
        "fleet_profile": profile.name if profile is not None else None,
        "fleet": fleet,
    }


def _hold() -> None:
    stopped = False

    def stop(*_: object) -> None:
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopped:
        time.sleep(0.5)


def survivors(record: Mapping[str, Any], root: Path) -> list[str]:
    """What of the recorded sandbox still exists: processes, ports, the store, the state file."""
    left = [f"process {pid}" for pid in record.get("processes", []) if _alive(int(pid))]
    ports: Iterable[int] = [*record.get("ports", [])]
    if record.get("engine_port"):
        ports = [*ports, int(record["engine_port"])]
    left += [f"port {port}" for port in ports if _listening(int(port))]
    if (
        record.get("store_owned")
        and record.get("store")
        and Path(record["store"]).exists()
    ):
        left.append("store")
    if (root / STATE_FILE).exists():
        left.append("state file")
    return left


def _prove_gone(record: Mapping[str, Any], root: Path) -> None:
    left = survivors(record, root)
    if left:
        raise SandboxPrincipalRefusal(
            "SANDBOX_TEARDOWN_INCOMPLETE", "still present: " + ", ".join(left)
        )


def teardown(
    root: Path,
    engine: LocalEngine,
    run: _Run,
    *,
    terminate: Terminator = _stop_process,
) -> None:
    """Stop every recorded process in reverse start order, then the engine; delete the store.

    ARBORA-DEPLOY-R019.10: the run moves to ``stopping``, and only after the
    proof that no process, port, store or state file remains, to ``idle``.
    A survivor moves the run to ``failed`` and refuses, naming it.
    """
    run.apply(SandboxEvent.STOP)
    record = run.record
    for pid in reversed(record.get("processes", [])):
        terminate(int(pid))
    if record.get("address"):
        engine.stand_down(record["address"])
    if record.get("store_owned") and record.get("store"):
        shutil.rmtree(record["store"], ignore_errors=True)
    run.path.unlink(missing_ok=True)
    try:
        _prove_gone(record, root)
    except SandboxPrincipalRefusal:
        run.apply(SandboxEvent.FAIL)
        raise
    record["state"] = transition(SandboxState.STOPPING, SandboxEvent.STOPPED).value


def _wait_for_holder(pid: int, state: Path) -> bool:
    """Signal the holding process and wait for its own teardown; False if it is gone."""
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    deadline = time.monotonic() + 6 * STOP_GRACE_S
    while state.exists() and _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    return not state.exists()


def _attach_engine(record: Mapping[str, Any], engine: LocalEngine) -> None:
    """Attach to a gone holder's engine, if it still listens, so this process may stop it."""
    port = int(record.get("engine_port") or 0)
    if record.get("address") and port and _listening(port):
        engine.ensure(port, Path(record["store"]), ("--auth-mode", "none"))


def _down_elsewhere(
    root: Path, record: dict[str, Any], engine: LocalEngine, terminate: Terminator
) -> None:
    """``down`` from another process than the holder: let the holder stop, else stop it here."""
    if _wait_for_holder(int(record["pid"]), root / STATE_FILE):
        _prove_gone(record, root)
        return
    _attach_engine(record, engine)
    teardown(root, engine, _Run(root, record), terminate=terminate)


def down(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    terminate: Terminator = _stop_process,
) -> bool:
    """Stop the sandbox and prove nothing of it remains; False when nothing runs."""
    root = _root(args.root)
    state = root / STATE_FILE
    if not state.exists():
        print("arbora-sandbox: nothing runs", file=sys.stderr)
        return False
    record = json.loads(state.read_text())
    if int(record["pid"]) != os.getpid():
        _down_elsewhere(root, record, engine, terminate)
    else:
        teardown(root, engine, _Run(root, record), terminate=terminate)
    return True


def main(argv: Sequence[str] | None, engine: LocalEngine) -> int:
    args = _arguments(argv)
    try:
        if args.command == "up":
            up(args, engine)
        else:
            down(args, engine)
    except (
        SandboxPrincipalRefusal,
        SandboxProfileError,
        SandboxTransitionRefused,
    ) as refusal:
        print(str(refusal), file=sys.stderr)
        return 2
    return 0
