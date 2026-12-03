"""The local no-auth sandbox command (ARBORA-DEPLOY-R019, ARBORA-IDENTITY-R004.10).

``arbora-sandbox up`` starts the engine in explicit no-auth mode on loopback with
a fresh store, mints the declared sandbox principals and holds until stopped.
``arbora-sandbox down`` stops it and deletes the store, which ends every
principal. The principals are admitted by the engine from the ``sandbox`` field
of the no-auth envelope; nothing here writes a credential. ``up`` proves the
live city route (R019.7); ``up --fixture-fleet`` starts and onboards the
fixture fleet and proves it covers the city (R019.8); ``arbora-sandbox drive``
replays a scenario through real producers (R019.9).
"""

from __future__ import annotations

import argparse
import asyncio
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
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from arbora.core.environment import inherited_environment
from arbora.deployment.sandbox_driver import (
    Door,
    DoorRefusal,
    LoopbackDoor,
    ScenarioRefusal,
    drive,
    load_scenario,
    parse_scenario,
    plan,
)
from arbora.deployment.sandbox_fleet import (
    MANIFEST_PATH,
    SandboxEntry,
    SandboxProfileError,
    load_sandbox_profile,
    manifest_roles,
)
from arbora.deployment.sandbox_run import (
    RUN_FILE,
    SandboxEvent,
    SandboxRun,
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
#: The served MCP path: the one address a local client calls for Arbora operations.
MCP_PATH = "/mcp"
#: The overstory city route and the page shell its document carries (R019.7).
CITY_ROUTE = "/apps/city"
CITY_SHELL = '<div id="root">'
#: The overstory build flag that mounts the labelled demo; the sandbox never passes it.
CITY_DEMO_FLAG = "VITE_CITY_SANDBOX"
#: How long ``up`` waits for the city route, a fixture connector and the catalog.
READY_TIMEOUT_S = 240.0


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
#: Fetches one loopback URL until it answers 2xx or the time passes: (status, body).
Fetch = Callable[[str, float], tuple[int, str]]
#: Lists each named loopback MCP URL's tools: the count, or the error it raised.
Prober = Callable[[Mapping[str, str], float], Mapping[str, int | BaseException]]
#: Whether each named loopback connector's health reports ``fixture_mode: true``.
Health = Callable[[Mapping[str, str]], Mapping[str, bool]]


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


def _inherits(name: str) -> bool:
    """Whether a child may inherit ``name``: no auth setting and no city demo flag."""
    return not _AMBIENT_AUTH.search(name) and name != CITY_DEMO_FLAG


def child_environment(rendered: Mapping[str, str], root: Path) -> dict[str, str]:
    """The environment of a sandbox child, built from the profile and nothing ambient.

    ARBORA-DEPLOY-R019.5: the sandbox runs anonymous over loopback with no
    credentials, so a child inherits no authentication, token, TLS or engine setting
    from the shell, and reads an empty config directory of its own instead of the
    user's (``ARBORA_CONFIG_DIR``). The rendered profile values are added on top.
    ARBORA-DEPLOY-R019.7: the city demo flag never passes, so the web UI
    co-service mounts the live Arbora source.
    """
    config = root / CONFIG_DIR
    config.mkdir(parents=True, exist_ok=True)
    kept = {k: v for k, v in inherited_environment().items() if _inherits(k)}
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
    up.add_argument(
        "--fixture-fleet",
        action="store_true",
        help="start and onboard one fixture connector per city role",
    )
    commands.add_parser("down", help="stop the sandbox and delete its store")
    driving = commands.add_parser(
        "drive", help="replay a scenario through real operations on the running sandbox"
    )
    driving.add_argument("scenario", help="a bundled scenario id or a file path")
    driving.add_argument(
        "--city-package", help="the arbora-city package directory (bundled scenarios)"
    )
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


def _fetch(url: str, timeout: float) -> tuple[int, str]:
    """GET ``url`` until it answers 2xx or ``timeout`` passes; status 0 means no answer."""
    import httpx

    deadline = time.monotonic() + timeout
    while True:
        try:
            # release-gate: not a connector; the sandbox reads its own loopback listener
            response = httpx.get(url, timeout=10.0, follow_redirects=True)
            status, body = response.status_code, response.text
        except httpx.HTTPError:
            status, body = 0, ""
        if 200 <= status < 300 or time.monotonic() >= deadline:
            return status, body
        time.sleep(1.0)


def start_web_ui(webui_port: int, fetch: Fetch) -> str:
    """Prove the web UI co-service serves the live city route; return its address.

    ARBORA-DEPLOY-R019.7: overstory runs as the serving process's co-service in
    the explicit no-auth mode on loopback, pointed at the sandbox Arbora, and
    no other web UI starts. ``up`` fetches ``/apps/city`` and requires a
    success status and the page shell; otherwise it refuses
    ``SANDBOX_CITY_ROUTE_UNAVAILABLE`` naming the status of the fetch.
    """
    url = f"http://{LOOPBACK}:{webui_port}{CITY_ROUTE}"
    status, body = fetch(url, READY_TIMEOUT_S)
    if not 200 <= status < 300:
        shown = str(status) if status else "no answer"
        raise SandboxPrincipalRefusal(
            "SANDBOX_CITY_ROUTE_UNAVAILABLE", f"{CITY_ROUTE} answered {shown}"
        )
    if CITY_SHELL not in body:
        raise SandboxPrincipalRefusal(
            "SANDBOX_CITY_ROUTE_UNAVAILABLE",
            f"{CITY_ROUTE} answered {status} without the page shell",
        )
    return url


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


def _fixture_health(urls: Mapping[str, str]) -> Mapping[str, bool]:
    """Each connector's ``/health``: true only when it reports ``fixture_mode: true``."""
    reports: dict[str, bool] = {}
    for name, url in urls.items():
        status, body = _fetch(url.removesuffix(MCP_PATH) + "/health", 10.0)
        try:
            reports[name] = status == 200 and json.loads(body)["fixture_mode"] is True
        except (ValueError, KeyError, TypeError):
            reports[name] = False
    return reports


def _incomplete(gaps: Iterable[str]) -> SandboxPrincipalRefusal:
    return SandboxPrincipalRefusal("SANDBOX_FLEET_INCOMPLETE", ", ".join(gaps))


def check_coverage(entries: Sequence[SandboxEntry]) -> None:
    """The connector SDK's coverage check over the bundled fixture descriptors.

    ARBORA-DEPLOY-R019.8: the manifest is the vendored city coverage manifest
    (``ARBORA-FLEET-R085.2``); ``check_fleet_coverage`` of
    ``SCION-CONNECTOR-CONTROL-R932`` proves the profiles cover every role,
    capability and stream kind of it.
    """
    try:
        from scion_sdk.fixtures.coverage import FleetCoverageError, check_fleet_coverage
        from scion_sdk.fixtures.fleet import load_descriptor
    except ImportError as exc:
        raise _incomplete(
            ["the connector SDK has no fixture fleet (SCION-CONNECTOR-CONTROL-R932)"]
        ) from exc
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    try:
        descriptors = {e.role: load_descriptor(e.profile) for e in entries}
        check_fleet_coverage(manifest, descriptors)
    except KeyError as exc:
        raise _incomplete([f"no bundled profile {exc.args[0]}"]) from exc
    except FleetCoverageError as exc:
        raise _incomplete(exc.missing) from exc


def fixture_command(entry: SandboxEntry) -> list[str]:
    """The SDK fixture fleet serving one profile on its loopback port, without authentication."""
    return [
        sys.executable,
        "-m",
        "scion_sdk.fixtures.fleet",
        "serve",
        entry.profile,
        "--port",
        str(entry.port),
    ]


def start_fixture_fleet(
    root: Path,
    engine_endpoint: str,
    seams: Seams,
    record: Callable[[int, int], None],
) -> dict[str, str]:
    """Start one fixture connector per city role, each on its own loopback port.

    ARBORA-DEPLOY-R019.8: the profile is ``ARBORA-FLEET-R085.2``'s. Each PID and
    port is recorded as it starts, so ``down`` stops it even after a refusal.
    Each connector must list its tools and report ``fixture_mode: true``;
    otherwise ``SANDBOX_FLEET_INCOMPLETE`` names each one that is down or not in
    fixture mode. Returns each server's loopback MCP URL.
    """
    profile = load_sandbox_profile()
    check_coverage(profile.entries)
    bind_plan({e.server: f"{LOOPBACK}:{e.port}" for e in profile.entries})
    environment = child_environment({"GRAPH_SERVICE_ENDPOINTS": engine_endpoint}, root)
    for entry in profile.entries:
        record(seams.launcher(fixture_command(entry), environment), entry.port)
    urls = {e.server: f"http://{LOOPBACK}:{e.port}{MCP_PATH}" for e in profile.entries}
    gaps = _fleet_gaps(urls, seams)
    if gaps:
        raise _incomplete(gaps)
    return urls


def _fleet_gaps(urls: Mapping[str, str], seams: Seams) -> list[str]:
    """Each fixture connector that lists no tools, or does not report fixture mode."""
    listed = seams.prober(urls, READY_TIMEOUT_S)
    down = [name for name in urls if not isinstance(listed.get(name), int)]
    mode = seams.health({n: u for n, u in urls.items() if n not in down})
    off = [f"{n} not in fixture mode" for n, on in mode.items() if not on]
    return sorted([f"{n} down" for n in down] + off)


def write_mcp_config(root: Path, urls: Mapping[str, str]) -> Path:
    """The sandbox's own ``mcp_config.json``: one loopback entry per ready connector.

    The serving process reads it from ``ARBORA_CONFIG_DIR`` and onboards each
    entry at boot, so no operator configuration can add a live endpoint.
    """
    bind_plan(
        {name: url.split("//", 1)[1].split("/", 1)[0] for name, url in urls.items()}
    )
    target = root / CONFIG_DIR / "mcp_config.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    servers = {
        name: {"url": url, "transport": "streamable-http"}
        for name, url in sorted(urls.items())
    }
    target.write_text(json.dumps({"mcpServers": servers}, indent=2))
    return target


def _read_catalog(servers: Sequence[str], door: Door) -> Any:
    """``fleet.catalog.list`` for ``servers``, retried while the serving process starts."""
    deadline = time.monotonic() + READY_TIMEOUT_S
    while True:
        try:
            return door(
                "find",
                "fleet.catalog.list",
                {"servers": list(servers), "kinds": ["tool"], "limit": 1000},
            )
        except Exception as exc:  # the serving process is still starting
            if time.monotonic() >= deadline:
                raise _incomplete(
                    [f"catalog unreadable ({type(exc).__name__})"]
                ) from exc
            time.sleep(1.0)


def require_fleet_catalog(servers: Iterable[str], door: Door) -> None:
    """``fleet.catalog.list`` must return a tool for every fixture server (R019.8).

    The read is retried until Arbora answers or the wait passes, because the
    serving process onboards the fleet at boot.
    """
    wanted = sorted(servers)
    value = _read_catalog(wanted, door)
    items = value.get("items", []) if isinstance(value, dict) else value or []
    listed = {item.get("server") for item in items if isinstance(item, dict)}
    missing = [f"{name} missing" for name in wanted if name not in listed]
    if missing:
        raise _incomplete(missing)


def _prove_served(
    webui_port: int, fleet: Mapping[str, str], seams: Seams, mcp_url: str
) -> str:
    """The city route answers (R019.7), and every fixture server is in the catalog (R019.8)."""
    city = start_web_ui(webui_port, seams.fetch)
    if fleet:
        require_fleet_catalog(fleet, seams.door(mcp_url))
    return city


def _record(state: Path, **fields: Any) -> None:
    """Write the one sandbox state file; ``down`` reads it to stop and clean."""
    current = json.loads(state.read_text()) if state.exists() else {}
    state.write_text(json.dumps({**current, **fields}))


@dataclass(frozen=True, slots=True)
class Seams:
    """The process, network and door seams ``up`` uses; tests inject recorders."""

    launcher: Launcher = _launch
    fetch: Fetch = _fetch
    prober: Prober = _probe_tools
    health: Health = _fixture_health
    door: Callable[[str], Door] = LoopbackDoor


#: The real seams: processes, the loopback network and the sandbox MCP door.
REAL_SEAMS = Seams()


def _start_fleet(
    args: argparse.Namespace, seams: Seams, root: Path, state: Path, engine: str
) -> dict[str, str]:
    """Start the fixture fleet when asked, record it, and write the sandbox MCP config.

    Without ``--fixture-fleet`` nothing starts and no config file is written.
    """

    def record(pid: int, port: int) -> None:
        current = json.loads(state.read_text())
        _record(
            state,
            processes=[*current["processes"], pid],
            ports=[*current["ports"], port],
        )

    if not getattr(args, "fixture_fleet", False):
        return {}  # the config directory stays empty (ARBORA-DEPLOY-R019.5)
    urls = start_fixture_fleet(root, engine, seams, record)
    _record(state, roles={e.role: e.server for e in load_sandbox_profile().entries})
    write_mcp_config(root, urls)
    return urls


def _start(
    args: argparse.Namespace,
    engine: LocalEngine,
    seams: Seams,
    root: Path,
    state: Path,
) -> tuple[dict[str, Any], Any, int, dict[str, str]]:
    """The work ``up`` names: plan the binds, start the engine, the fleet and the serving process."""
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
    fleet = _start_fleet(
        args, seams, root, state, rendered["environment"]["GRAPH_SERVICE_ENDPOINTS"]
    )
    serving_pid = seams.launcher(
        serving_command(serving_port), child_environment(rendered["environment"], root)
    )
    mcp_url = f"http://{LOOPBACK}:{serving_port}{MCP_PATH}"
    processes = json.loads(state.read_text())["processes"]
    _record(state, processes=[*processes, serving_pid], mcp_url=mcp_url)
    rendered["city"] = _prove_served(webui_port, fleet, seams, mcp_url)
    return rendered, endpoint, serving_port, fleet


def up(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    hold: bool = True,
    seams: Seams = REAL_SEAMS,
) -> dict[str, Any]:
    """Start the engine, the serving process and its web UI co-service.

    ARBORA-DEPLOY-R019: the serving process starts in the rendered no-auth
    environment on loopback with the web UI co-service enabled; its PID is
    recorded so ``down`` stops exactly that process. The summary names no secret.
    The run follows ``SandboxRun`` (ARBORA-DEPLOY-R019.6): ``start`` before the work,
    ``ready`` after it succeeded, ``fail`` when it raised. Tests replace the
    process, network and door ``seams``.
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
        rendered, endpoint, serving_port, fleet = _start(
            args, engine, seams, root, state
        )
    except Exception:
        run.apply(SandboxEvent.FAIL)
        raise
    run.apply(SandboxEvent.READY)
    summary = {
        "address": endpoint.address,
        "serving": f"{LOOPBACK}:{serving_port}",
        "mcp_url": f"http://{LOOPBACK}:{serving_port}{MCP_PATH}",
        "webui": rendered["listeners"]["webui"],
        "city": rendered["city"],
        "fixture_fleet": sorted(fleet),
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


def drive_scenario(
    args: argparse.Namespace,
    *,
    door: Callable[[str], Door] = LoopbackDoor,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Replay one scenario on the running sandbox (ARBORA-DEPLOY-R019.9).

    The run must be ``Running``; any other state refuses
    ``SANDBOX_TRANSITION_REFUSED`` before anything is read or fired. Roles and
    producers resolve first; the run then moves to ``Driving`` and back to
    ``Running``, or to ``Failed`` when a producer refuses a step.
    """
    root = _root(args.root)
    run = SandboxRun.resume(root)
    transition(run.state, SandboxEvent.DRIVE)
    record = json.loads((root / STATE_FILE).read_text())
    package = getattr(args, "city_package", None)
    scenario = parse_scenario(
        load_scenario(args.scenario, Path(package) if package else None),
        manifest_roles(),
    )
    arbora = door(str(record["mcp_url"]))
    calls = plan(scenario, record.get("roles") or {}, arbora)
    run.apply(SandboxEvent.DRIVE)
    try:
        report = drive(calls, arbora, sleep=sleep)
    except BaseException:
        run.apply(SandboxEvent.FAIL)
        raise
    run.apply(SandboxEvent.DRIVE_DONE)
    print(json.dumps({"scenario": scenario.id, "steps": report}), flush=True)
    return report


def main(argv: Sequence[str] | None, engine: LocalEngine) -> int:
    args = _arguments(argv)
    commands: dict[str, Callable[[], object]] = {
        "up": lambda: up(args, engine),
        "drive": lambda: drive_scenario(args),
        "down": lambda: down(args, engine),
    }
    try:
        commands[args.command]()
    except (
        DoorRefusal,
        SandboxPrincipalRefusal,
        SandboxProfileError,
        SandboxTransitionRefused,
        ScenarioRefusal,
    ) as refusal:
        print(str(refusal), file=sys.stderr)
        return 2
    return 0
