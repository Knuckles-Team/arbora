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
import re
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
    RUN_FILE,
    SandboxEvent,
    SandboxRun,
    SandboxState,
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


#: Ambient names that would turn credentials, TLS or an upstream login on in a child.
_AMBIENT_AUTH = re.compile(
    r"AUTH|TOKEN|OIDC|OAUTH|JWKS|SECRET|TLS|SSL|CERT|CA_BUNDLE|CREDENTIAL|PASSWORD"
    r"|ISSUER|AUDIENCE|GRAPH_SERVICE|ENGINE_",
    re.IGNORECASE,
)
#: The one per-sandbox config directory: empty, so no user or host config reaches the child.
CONFIG_DIR = "config"


def child_environment(rendered: Mapping[str, str], root: Path) -> dict[str, str]:
    """The environment of a sandbox child, built from the profile and nothing ambient.

    ARBORA-DEPLOY-R019.5: the sandbox runs anonymous over loopback with no
    credentials, so a child inherits no authentication, token, TLS or engine setting
    from the shell, and reads an empty config directory of its own instead of the
    user's (``ARBORA_CONFIG_DIR``). The rendered profile values are added on top.
    """
    config = root / CONFIG_DIR
    config.mkdir(parents=True, exist_ok=True)
    kept = {
        k: v for k, v in inherited_environment().items() if not _AMBIENT_AUTH.search(k)
    }
    return {**kept, **rendered, "ARBORA_CONFIG_DIR": str(config)}


def _launch(command: Sequence[str], environment: Mapping[str, str]) -> int:
    """Start ``command`` detached from this terminal, on loopback, and return its PID.

    ``environment`` is the complete child environment (:func:`child_environment`);
    nothing ambient is added here.
    """
    process = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argv, no shell
        list(command),
        env=dict(environment),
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


def bind_plan(listeners: Mapping[str, str]) -> dict[str, str]:
    """The listeners the sandbox opens, each proven loopback before anything starts.

    ARBORA-DEPLOY-R019.5: ``listeners`` maps a listener name (the engine, Arbora, the
    web UI, a fixture connector) to its ``host:port`` address. Any address that is not
    a literal loopback (``127.0.0.1`` or ``::1``), including ``0.0.0.0``, refuses
    ``SANDBOX_NOT_LOOPBACK`` naming the listener and the address. No setting widens a
    bind; the plan is the only source of the addresses the commands bind.
    """
    from arbora.identity.sandbox_principal import is_loopback_host

    for name, address in listeners.items():
        host = address.rsplit(":", 1)[0].strip("[]") if ":" in address else address
        if not is_loopback_host(host):
            raise SandboxPrincipalRefusal(
                "SANDBOX_NOT_LOOPBACK",
                f"listener {name} binds {address}; the sandbox binds loopback only",
            )
    return dict(listeners)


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


def _record(state: Path, **fields: Any) -> None:
    """Write the one sandbox state file; ``down`` reads it to stop and clean."""
    current = json.loads(state.read_text()) if state.exists() else {}
    state.write_text(json.dumps({**current, **fields}))


def _start(
    args: argparse.Namespace,
    engine: LocalEngine,
    launcher: Launcher,
    root: Path,
    state: Path,
) -> tuple[dict[str, Any], Any, int, Any]:
    """The work ``up`` names: plan the binds, then start the engine and the serving process."""
    store = Path(tempfile.mkdtemp(prefix="store-", dir=root))
    port = args.port or _free_port()
    webui_port = getattr(args, "webui_port", DEFAULT_WEBUI_PORT)
    serving_port = getattr(args, "serving_port", 0) or _free_port()
    # The state file exists from here, so a failed start is cleaned by ``down``.
    _record(
        state,
        pid=os.getpid(),
        store=str(store),
        address=None,
        processes=[],
        ports=[port, serving_port, webui_port],
    )
    rendered = render_sandbox(engine_port=port, webui_port=webui_port)
    bind_plan({**rendered["listeners"], "serving": f"{LOOPBACK}:{serving_port}"})
    endpoint = engine.ensure(port, store, ("--auth-mode", "none"))
    _record(state, address=endpoint.address)
    serving_pid = launcher(
        serving_command(serving_port), child_environment(rendered["environment"], root)
    )
    _record(state, processes=[serving_pid])
    return rendered, endpoint, serving_port, serving_pid


def up(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    hold: bool = True,
    launcher: Launcher = _launch,
) -> dict[str, Any]:
    """Start the engine, the serving process and its web UI co-service.

    ARBORA-DEPLOY-R019: the serving process starts in the rendered no-auth
    environment on loopback with the web UI co-service enabled; its PID is
    recorded so ``down`` stops exactly that process. The summary names no secret.
    The run follows ``SandboxRun`` (ARBORA-DEPLOY-R019.6): ``start`` before the work,
    ``ready`` after it succeeded, ``fail`` when it raised.
    """
    resolve_engine()
    root = _root(args.root)
    state = root / STATE_FILE
    if state.exists() or SandboxRun.resume(root).state is not SandboxState.IDLE:
        raise SandboxPrincipalRefusal(
            "SANDBOX_PRINCIPAL_DUPLICATE", "a sandbox is already up; run down first"
        )
    pairs = [(args.principal, SANDBOX_TENANTS[0])]
    if args.second_tenant_principal:
        pairs.append((args.second_tenant_principal, SANDBOX_TENANTS[1]))
    principals = mint_sandbox_principals(pairs, profile="sandbox", bind_host=LOOPBACK)
    root.mkdir(parents=True, exist_ok=True)
    run = SandboxRun(root)
    run.apply(SandboxEvent.START)
    try:
        rendered, endpoint, serving_port, _ = _start(
            args, engine, launcher, root, state
        )
    except Exception:
        run.apply(SandboxEvent.FAIL)
        raise
    run.apply(SandboxEvent.READY)
    summary = {
        "address": endpoint.address,
        "serving": f"{LOOPBACK}:{serving_port}",
        "webui": rendered["listeners"]["webui"],
        "environment": rendered["environment"],
        "principals": [
            {"principal": p.principal, "tenant": p.tenant, "role": p.role}
            for p in principals
        ],
    }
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


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False  # not a process; kill(0, 0) would probe the whole group
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        # A terminated child that nobody has reaped yet is a zombie: it runs nothing.
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _listening(port: int) -> bool:
    import socket

    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((LOOPBACK, port)) == 0


#: How long the teardown proof waits for a stopped process to exit and a port to close.
TEARDOWN_WAIT_S = 30.0


def teardown(
    root: Path,
    record: Mapping[str, Any],
    engine: LocalEngine,
    *,
    terminate: Terminator = _terminate,
    alive: Callable[[int], bool] = _alive,
    listening: Callable[[int], bool] = _listening,
) -> None:
    """Stop everything in reverse start order, delete the store, then prove it is gone.

    ARBORA-DEPLOY-R019.10: the processes stop last-started first, the engine stops
    after them, the store, the state file and the run file are deleted, and a process
    that still runs or a sandbox port that still listens refuses
    ``SANDBOX_TEARDOWN_INCOMPLETE`` naming each one. Only the sandbox directory is
    deleted.
    """
    processes = [int(pid) for pid in record.get("processes", [])]
    for pid in reversed(processes):
        terminate(pid)
    if record.get("address"):
        engine.stand_down(record["address"])
    if record.get("store"):
        shutil.rmtree(record["store"], ignore_errors=True)
    (root / STATE_FILE).unlink(missing_ok=True)
    (root / RUN_FILE).unlink(missing_ok=True)
    ports = [int(port) for port in record.get("ports", [])]

    def remaining() -> list[str]:
        return [f"process {pid}" for pid in processes if alive(pid)] + [
            f"port {port}" for port in ports if listening(port)
        ]

    # A stopped process takes a moment to exit; the proof waits that long, no longer.
    deadline = time.monotonic() + TEARDOWN_WAIT_S
    left = remaining()
    while left and time.monotonic() < deadline:
        time.sleep(0.2)
        left = remaining()
    if left:
        raise SandboxPrincipalRefusal(
            "SANDBOX_TEARDOWN_INCOMPLETE", "still running: " + ", ".join(left)
        )


def down(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    terminate: Terminator = _terminate,
    alive: Callable[[int], bool] = _alive,
    listening: Callable[[int], bool] = _listening,
) -> bool:
    """Stop the holding process, the processes ``up`` launched, and the engine; delete the store.

    A run in ``Idle`` prints that nothing runs and applies no event
    (ARBORA-DEPLOY-R019.6); otherwise ``stop`` precedes the teardown and ``stopped``
    follows its proof, or ``fail`` when something remains (ARBORA-DEPLOY-R019.10).
    """
    root = _root(args.root)
    state = root / STATE_FILE
    if not state.exists():
        return False
    record = json.loads(state.read_text())
    if record["pid"] != os.getpid():
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(record["pid"]), signal.SIGTERM)
            return True
    run = SandboxRun.resume(root)
    if run.state is SandboxState.IDLE:
        run = SandboxRun(root, SandboxState.FAILED)
    run.apply(SandboxEvent.STOP)
    try:
        teardown(
            root, record, engine, terminate=terminate, alive=alive, listening=listening
        )
    except SandboxPrincipalRefusal:
        run.state = SandboxState.STOPPING
        run.apply(SandboxEvent.FAIL)
        raise
    return True


def main(argv: Sequence[str] | None, engine: LocalEngine) -> int:
    args = _arguments(argv)
    try:
        if args.command == "up":
            up(args, engine)
        else:
            down(args, engine)
    except SandboxPrincipalRefusal as refusal:
        print(str(refusal), file=sys.stderr)
        return 2
    return 0
