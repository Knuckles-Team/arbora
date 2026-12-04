"""The local no-auth sandbox command (ARBORA-DEPLOY-R019, ARBORA-IDENTITY-R004.10).

``arbora-sandbox up`` starts the engine in explicit no-auth mode on loopback with
a fresh store, mints the declared sandbox principals and holds until stopped.
``arbora-sandbox down`` stops it and deletes the store, which ends every
principal. The principals are admitted by the engine from the ``sandbox`` field
of the no-auth envelope; nothing here writes a credential.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import signal
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from arbora.core.environment import inherited_environment
from arbora.deployment.sandbox_run import (
    SandboxEvent,
    SandboxRun,
    SandboxState,
    SandboxTransitionRefused,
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
#: The sandbox-local configuration directory name, inside the sandbox state directory.
DEFAULT_CONFIG_DIR = Path("config")


def _root(override: str | None) -> Path:
    if override:
        return Path(override)
    import platformdirs

    return (
        Path(platformdirs.user_runtime_dir("arbora", ensure_exists=False)) / "sandbox"
    )


#: Starts one process and returns its PID. Tests inject a recorder.
Launcher = Callable[[Sequence[str], Mapping[str, str]], int]
#: Stops one process by PID. Tests inject a recorder.
Terminator = Callable[[int], None]


class LocalEngine(Protocol):
    """The local engine a sandbox runs on, composed by the process that starts it.

    ``ensure`` starts (or reuses) the engine on ``port`` over ``persist_dir`` and returns its
    endpoint, which carries ``address``; ``stand_down`` stops the engine at ``address``.
    """

    def ensure(
        self, port: int, persist_dir: Path, extra_args: Sequence[str]
    ) -> Any: ...

    def stand_down(self, address: str) -> None: ...


def _launch(command: Sequence[str], environment: Mapping[str, str]) -> int:
    """Start ``command`` detached from this terminal, on loopback, and return its PID."""
    process = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argv, no shell
        list(command),
        env={**inherited_environment(), **environment},
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    return process.pid


def _terminate(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)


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
    up.add_argument("--port", type=int, default=0, help="engine loopback port")
    up.add_argument(
        "--serving-port",
        type=int,
        default=0,
        help="serving process loopback port (a free port by default)",
    )
    up.add_argument(
        "--webui-port",
        type=int,
        default=DEFAULT_WEBUI_PORT,
        help="web UI co-service loopback port",
    )
    commands.add_parser("down", help="stop the sandbox and delete its store")
    return parser.parse_args(argv)


def _free_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind((LOOPBACK, 0))
        return int(probe.getsockname()[1])


def render_sandbox(
    *,
    engine_port: int,
    webui_port: int = DEFAULT_WEBUI_PORT,
    bind_host: str = LOOPBACK,
    config_dir: Path = DEFAULT_CONFIG_DIR,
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
            "ARBORA_CONFIG_DIR": str(config_dir),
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


def bind_plan(listeners: Mapping[str, tuple[str, int]]) -> dict[str, str]:
    """The listener addresses the sandbox opens, or a refusal before any process starts.

    ARBORA-DEPLOY-R019.5: every listener (the engine, Arbora, the web UI and each fixture
    connector) binds ``127.0.0.1`` or ``::1`` only. The plan reads no setting that widens a
    bind; an address that is not a literal loopback address, ``0.0.0.0`` included, refuses
    ``SANDBOX_NOT_LOOPBACK`` naming the listener and the address.
    """
    from arbora.identity.sandbox_principal import is_loopback_host

    plan: dict[str, str] = {}
    for name, (address, port) in listeners.items():
        if not is_loopback_host(address):
            raise SandboxPrincipalRefusal(
                "SANDBOX_NOT_LOOPBACK",
                f"the {name} listener binds {address}, which is not a loopback address",
            )
        plan[name] = f"[{address}]:{port}" if ":" in address else f"{address}:{port}"
    return plan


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


def _ports(args: argparse.Namespace) -> dict[str, int]:
    return {
        "engine": args.port or _free_port(),
        "serving": getattr(args, "serving_port", 0) or _free_port(),
        "webui": getattr(args, "webui_port", DEFAULT_WEBUI_PORT),
    }


def _checked_binds(
    ports: Mapping[str, int], listener_hosts: Mapping[str, str] | None
) -> dict[str, str]:
    """ARBORA-DEPLOY-R019.5: the bind plan for every listener, before any process starts."""
    hosts = {name: LOOPBACK for name in ports} | dict(listener_hosts or {})
    return bind_plan({name: (hosts[name], port) for name, port in ports.items()})


def _principals(args: argparse.Namespace) -> tuple[Any, ...]:
    pairs = [(args.principal, SANDBOX_TENANTS[0])]
    if args.second_tenant_principal:
        pairs.append((args.second_tenant_principal, SANDBOX_TENANTS[1]))
    return mint_sandbox_principals(pairs, profile="sandbox", bind_host=LOOPBACK)


def _record(state: Path, record: Mapping[str, Any]) -> None:
    state.write_text(json.dumps(record))


def _start(
    args: argparse.Namespace,
    engine: LocalEngine,
    launcher: Launcher,
    ports: Mapping[str, int],
) -> dict[str, Any]:
    """The work of the ``start`` event: the engine, then the serving process."""
    root = _root(args.root)
    state = root / STATE_FILE
    store = Path(tempfile.mkdtemp(prefix="store-", dir=root))
    record: dict[str, Any] = {
        "pid": os.getpid(),
        "store": str(store),
        "address": None,
        "processes": [],
    }
    rendered = render_sandbox(
        engine_port=ports["engine"],
        webui_port=ports["webui"],
        config_dir=root / DEFAULT_CONFIG_DIR,
    )
    endpoint = engine.ensure(ports["engine"], store, ("--auth-mode", "none"))
    record["address"] = endpoint.address
    _record(state, record)
    record["processes"].append(
        launcher(serving_command(ports["serving"]), rendered["environment"])
    )
    _record(state, record)
    return {
        "address": endpoint.address,
        "serving": f"{LOOPBACK}:{ports['serving']}",
        "webui": rendered["listeners"]["webui"],
        "environment": rendered["environment"],
        "principals": [
            {"principal": p.principal, "tenant": p.tenant, "role": p.role}
            for p in _principals(args)
        ],
    }


def up(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    hold: bool = True,
    launcher: Launcher = _launch,
    listener_hosts: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Start the engine, the serving process and its web UI co-service.

    ARBORA-DEPLOY-R019: the serving process starts in the rendered no-auth
    environment on loopback with the web UI co-service enabled; its PID is
    recorded so ``down`` stops exactly that process. The summary names no secret.
    ARBORA-DEPLOY-R019.5: the bind plan is checked before any process starts.
    ARBORA-DEPLOY-R019.6: the run is a ``SandboxRun``; each event is applied only after
    the work it names has succeeded, and a failure while starting applies ``fail``.
    ``listener_hosts`` can only name an address for the bind plan to check; the plan
    refuses any that is not loopback, so it never widens a bind.
    """
    resolve_engine()
    root = _root(args.root)
    ports = _ports(args)
    _checked_binds(ports, listener_hosts)
    if (root / STATE_FILE).exists():
        raise SandboxPrincipalRefusal(
            "SANDBOX_PRINCIPAL_DUPLICATE", "a sandbox is already up; run down first"
        )
    _principals(args)
    run = SandboxRun.resume(root)
    root.mkdir(parents=True, exist_ok=True)
    run.apply(SandboxEvent.START)
    try:
        summary = _start(args, engine, launcher, ports)
        run.apply(SandboxEvent.READY)
    except BaseException:
        run.apply(SandboxEvent.FAIL)
        raise
    print(json.dumps(summary), flush=True)
    if hold:
        _hold()
        down(args, engine)
    return summary


def _hold() -> None:
    stopped = False

    def stop(*_: object) -> None:
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopped:
        time.sleep(0.5)


def _signalled_holder(record: Mapping[str, Any]) -> bool:
    """True when another live process holds the sandbox and was asked to stop it."""
    if not record or record["pid"] == os.getpid():
        return False
    with contextlib.suppress(ProcessLookupError):
        os.kill(int(record["pid"]), signal.SIGTERM)
        return True
    return False


def _teardown(
    record: Mapping[str, Any], engine: LocalEngine, terminate: Terminator
) -> None:
    for pid in record.get("processes", []):
        terminate(int(pid))
    if record.get("address"):
        engine.stand_down(record["address"])
    if record.get("store"):
        shutil.rmtree(record["store"], ignore_errors=True)


def _stored(root: Path) -> dict[str, Any]:
    state = root / STATE_FILE
    record: dict[str, Any] = json.loads(state.read_text()) if state.exists() else {}
    return record


def _stop(
    run: SandboxRun,
    root: Path,
    record: Mapping[str, Any],
    engine: LocalEngine,
    terminate: Terminator,
) -> bool:
    if run.state is not SandboxState.STOPPING:
        run.apply(SandboxEvent.STOP)
    try:
        _teardown(record, engine, terminate)
        (root / STATE_FILE).unlink(missing_ok=True)
    except BaseException:
        run.apply(SandboxEvent.FAIL)
        raise
    run.apply(SandboxEvent.STOPPED)
    return True


def down(
    args: argparse.Namespace, engine: LocalEngine, *, terminate: Terminator = _terminate
) -> bool:
    """Stop the holding process, the processes ``up`` launched, and the engine; delete the store.

    ARBORA-DEPLOY-R019.6: on an ``Idle`` run it prints that nothing runs and applies no
    event. Otherwise it applies ``stop``, does the teardown, then applies ``stopped``;
    a teardown that fails applies ``fail``.
    """
    root = _root(args.root)
    run = SandboxRun.resume(root)
    record = _stored(root)
    if run.state is SandboxState.IDLE and not record:
        print("nothing runs", flush=True)
        return False
    return _signalled_holder(record) or _stop(run, root, record, engine, terminate)


def main(argv: Sequence[str] | None, engine: LocalEngine) -> int:
    args = _arguments(argv)
    try:
        if args.command == "up":
            up(args, engine)
        else:
            down(args, engine)
    except (SandboxPrincipalRefusal, SandboxTransitionRefused) as refusal:
        print(str(refusal), file=sys.stderr)
        return 2
    return 0
