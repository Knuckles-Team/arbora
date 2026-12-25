"""The local no-auth arbora-city command (ARBORA-DEPLOY-R019, ARBORA-IDENTITY-R004.10).

``arbora-city up`` starts the engine in explicit no-auth mode on loopback with
a fresh store, mints the declared arbora-city principals and holds until stopped.
``arbora-city down`` stops it and deletes the store, which ends every
principal. The principals are admitted by the engine from the ``sandbox`` field
of the no-auth envelope; nothing here writes a credential.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from typing import Any, Protocol

from arbora.core.environment import read_env
from arbora.core.own_python import installed_only, python_command
from arbora.deployment.arbora_city_base import (
    BASE_DIR,
    BaseRun,
    Runner,
    base_command,
    base_environment,
    cleanups,
    failed_cleanups,
    prepare,
)
from arbora.deployment.arbora_city_fleet import (
    ArboraCityFleetProfile,
    FixtureEntry,
    load_arbora_city_profile,
    on_ports,
)
from arbora.deployment.arbora_city_keys import ListenerKeys, servers_in_fixture_mode
from arbora.deployment.arbora_city_packages import (
    PackagesRefused,
    PackagesUnavailable,
    ensure_packages,
)
from arbora.deployment.arbora_city_run import (
    RUN_STATE_FILE,
    ArboraCityEvent,
    ArboraCityRun,
    ArboraCityState,
    ArboraCityTransitionRefused,
)
from arbora.identity.arbora_city_principal import (
    ARBORA_CITY_TENANTS,
    ROLES,
    ArboraCityPrincipalRefusal,
    mint_arbora_city_principals,
)
from arbora.security.local_access import bearer_for

logger = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
#: The file descriptor the children write to (ARBORA-DEPLOY-R019.22).
STDERR = 2
#: Free ports are chosen from ``LOWEST_PORT`` up to the range for outgoing connections;
#: ``FIRST_OUTGOING_PORT`` is the start of that range where the system does not tell it.
LOWEST_PORT = 10_000
FIRST_OUTGOING_PORT = 32_768
PORT_TRIES = 50
STATE_FILE = "arbora-city.json"
#: The explicit no-auth mode of the serving process and of the web UI co-service.
NO_AUTH_MODE = "none"
#: The mode arbora-city reports in its health: ``arbora-evals`` refuses any other target.
ARBORA_CITY_MODE = "arbora-city"
#: Where a connector of the fleet comes from: recorded answers, or a real bounded connector.
ORIGIN_FIXTURE = "fixture"
ORIGIN_BASE = "base"
#: The web UI co-service's own listener; never the serving process's port.
DEFAULT_WEBUI_PORT = 8080
#: The arbora-city-local configuration directory name, inside the arbora-city state directory.
DEFAULT_CONFIG_DIR = Path("config")
#: The one action policy file arbora-city renders for its own start-up work.
ACTION_POLICY_FILENAME = "action_policy.json"


def _root(override: str | None) -> Path:
    if override:
        return Path(override)
    import platformdirs

    return (
        Path(platformdirs.user_runtime_dir("arbora", ensure_exists=False))
        / "arbora-city"
    )


#: Starts one process and returns its PID. Tests inject a recorder.
Launcher = Callable[[Sequence[str], Mapping[str, str]], int]
#: Stops one process by PID. Tests inject a recorder.
Terminator = Callable[[int], None]


class LocalEngine(Protocol):
    """The local engine an arbora-city runs on, composed by the process that starts it.

    ``ensure`` starts (or reuses) the engine on ``port`` over ``persist_dir`` and returns its
    endpoint, which carries ``address``; ``stand_down`` stops the engine at ``address``.
    """

    def ensure(
        self, port: int, persist_dir: Path, extra_args: Sequence[str]
    ) -> Any: ...

    def stand_down(self, address: str) -> None: ...


#: The only ambient names an arbora-city child receives: where its executables, home, locale,
#: temporary files and interpreter live. Every one is declared and read through the
#: settings accessor; nothing else of this process's environment reaches a child, so no
#: credential, token or demo flag does (ARBORA-DEPLOY-R019.5, ARBORA-DEPLOY-R019.7).
CHILD_ENVIRONMENT_ALLOWED = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "TZ",
    "VIRTUAL_ENV",
    "PYTHONPATH",
    # Where the serving process keeps the secret its local clients read.
    "XDG_DATA_HOME",
)


def child_environment(rendered: Mapping[str, str]) -> dict[str, str]:
    """The complete environment of an arbora-city child: the allow-list, then the profile."""
    allowed = {name: read_env(name) for name in CHILD_ENVIRONMENT_ALLOWED}
    present = {name: str(value) for name, value in allowed.items() if value}
    return {**installed_only(present), **rendered}


def _launch(command: Sequence[str], environment: Mapping[str, str]) -> int:
    """Start ``command`` detached from this terminal, on loopback, and return its PID."""
    process = subprocess.Popen(  # nosec B603 - fixed argv, no shell
        list(command),
        env=child_environment(environment),
        stdin=subprocess.DEVNULL,
        # The standard output of ``up`` holds its one summary line and nothing else.
        stdout=STDERR,
        start_new_session=True,
    )
    return process.pid


def _terminate(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)


def serving_command(serving_port: int) -> list[str]:
    """The serving process, bound to loopback. The web UI is its co-service."""
    return python_command(
        "-c",
        "from arbora.console import main; main()",
        "--transport",
        "streamable-http",
        "--host",
        LOOPBACK,
        "--port",
        str(serving_port),
    )


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="arbora-city")
    parser.add_argument("--root", help="the arbora-city state directory")
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("up", help="start arbora-city and hold until stopped")
    up.add_argument("--principal", choices=ROLES, default="operator")
    up.add_argument(
        "--second-tenant-principal",
        choices=ROLES,
        help=f"also mint a principal in {ARBORA_CITY_TENANTS[1]} with this role",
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
        "--release-index",
        metavar="URL",
        help=(
            "http loopback package index of a connector SDK release that is not"
            " published yet (the public index by default)"
        ),
    )
    commands.add_parser("down", help="stop arbora-city and delete its store")
    return parser.parse_args(argv)


def _first_outgoing_port() -> int:
    """The first port the system gives to outgoing connections."""
    try:
        return int(
            Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split()[0]
        )
    except (OSError, ValueError, IndexError):
        return FIRST_OUTGOING_PORT


def _hold_a_free_port(first: int) -> socket.socket | None:
    """A socket bound to a random loopback port from ``LOWEST_PORT`` up to ``first``."""
    held = socket.socket()
    try:
        held.bind((LOOPBACK, LOWEST_PORT + secrets.randbelow(first - LOWEST_PORT)))
    except OSError:
        held.close()
        return None
    return held


def _free_ports(count: int) -> list[int]:
    """``count`` different free loopback ports; all are held until the last one is chosen.

    ARBORA-DEPLOY-R019.24: none is in the range for outgoing connections, where one of
    arbora-city's own requests could take it before the process that needs it binds it.
    """
    first = max(_first_outgoing_port(), LOWEST_PORT + 1)
    tries = (_hold_a_free_port(first) for _ in range(count * PORT_TRIES))
    held = list(islice(filter(None, tries), count))
    ports = [int(probe.getsockname()[1]) for probe in held]
    for probe in held:
        probe.close()
    if len(ports) < count:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PROCESS_ENDED", "no free loopback port was found"
        )
    return ports


def _free_port() -> int:
    return _free_ports(1)[0]


def render_arbora_city(
    *,
    engine_port: int,
    webui_port: int = DEFAULT_WEBUI_PORT,
    bind_host: str = LOOPBACK,
    config_dir: Path = DEFAULT_CONFIG_DIR,
) -> dict[str, Any]:
    """The arbora-city environment and listeners, rendered without starting anything.

    ARBORA-DEPLOY-R019, R019.1: the serving process and the web UI co-service
    both run in the explicit no-auth mode, and every listener is loopback. A
    non-loopback bind refuses before anything is rendered.
    """
    from arbora.identity.arbora_city_principal import is_loopback_host

    if not is_loopback_host(bind_host):
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PRINCIPAL_NOT_LOOPBACK",
            "the arbora-city listener must be a literal loopback address",
        )
    return {
        "environment": {
            "ARBORA_CONFIG_DIR": str(config_dir),
            "ARBORA_AUTH_MODE": NO_AUTH_MODE,
            "WEBUI_AUTH_MODE": NO_AUTH_MODE,
            "ENABLE_WEB_UI": "true",
            "ARBORA_WEBUI_PORT": str(webui_port),
            "GRAPH_SERVICE_ENDPOINTS": f"tcp://{bind_host}:{engine_port}",
            # ARBORA-DEPLOY-R019.11: the one policy file ``_start`` writes into
            # the arbora-city config directory before any child starts; the action
            # policy owner reads it in the serving process and in each one-shot.
            "ACTION_POLICY_PATH": str(config_dir / ACTION_POLICY_FILENAME),
        },
        "listeners": {
            "engine": f"{bind_host}:{engine_port}",
            "webui": f"{bind_host}:{webui_port}",
        },
        "co_services": ["webui"],
    }


def bind_plan(listeners: Mapping[str, tuple[str, int]]) -> dict[str, str]:
    """The listener addresses arbora-city opens, or a refusal before any process starts.

    ARBORA-DEPLOY-R019.5: every listener (the engine, Arbora, the web UI and each fixture
    connector) binds ``127.0.0.1`` or ``::1`` only. The plan reads no setting that widens a
    bind; an address that is not a literal loopback address, ``0.0.0.0`` included, refuses
    ``ARBORA_CITY_NOT_LOOPBACK`` naming the listener and the address.
    """
    from arbora.identity.arbora_city_principal import is_loopback_host

    plan: dict[str, str] = {}
    for name, (address, port) in listeners.items():
        if not is_loopback_host(address):
            raise ArboraCityPrincipalRefusal(
                "ARBORA_CITY_NOT_LOOPBACK",
                f"the {name} listener binds {address}, which is not a loopback address",
            )
        plan[name] = f"[{address}]:{port}" if ":" in address else f"{address}:{port}"
    return plan


def resolve_engine(pinned: str | None = None, installed: str | None = None) -> str:
    """The engine version arbora-city starts: the one the package pins, or a refusal.

    ARBORA-DEPLOY-R019.2: the pin is read from the installed package metadata
    (the exact ``medulla==X`` requirement). An available engine that differs
    refuses ``ARBORA_CITY_ENGINE_VERSION_MISMATCH`` naming both versions; a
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
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_ENGINE_VERSION_MISMATCH",
            f"the engine is {installed}, the lock pins {pinned or 'none'}",
        )
    return pinned


# -- the stack arbora-city starts around the engine -------------------------------------

#: The fixture connector arbora-city serves one profile with (``SCION-CONNECTOR-CONTROL-R932``).
FIXTURE_FLEET_MODULE = "scion_sdk.fixtures.fleet"
#: The city route of the web UI and a marker of its page shell (``OVERSTORY-CITYHOST-R001``).
CITY_ROUTE = "/apps/city"
CITY_SHELL_MARKER = '<div id="root"'
#: How long ``up`` waits for a listener or the city route before it refuses.
READY_TIMEOUT_S = 300.0


def _alive(pid: int) -> bool:
    """True when ``pid`` runs; a terminated child nobody has reaped yet runs nothing."""
    if pid <= 0:
        return False  # not a process; kill(0, 0) would probe the whole group
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((LOOPBACK, port)) == 0


def _http_get(url: str) -> tuple[int | None, str]:
    """``(status, body)`` of one GET, or ``(None, "")`` when nothing answers."""
    try:
        with urllib.request.urlopen(url, timeout=10) as reply:  # nosec B310 - loopback http URL built here
            return int(reply.status), reply.read(1_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as refused:
        return int(refused.code), ""
    except (urllib.error.URLError, OSError):
        return None, ""


def _run_one_shot(command: Sequence[str], environment: Mapping[str, str]) -> int:
    """Run one operator command to its end under the arbora-city environment."""
    return subprocess.run(  # nosec B603 - fixed argv, no shell
        list(command), env=child_environment(environment), check=False, stdout=STDERR
    ).returncode


def bundled_city_coverage_path() -> Path:
    """Where the build bundles the city coverage manifest (ARBORA-DEPLOY-R019.8)."""
    return Path(__file__).resolve().parent / "data" / "city-coverage.json"


def _city_manifest() -> dict[str, Any]:
    """The arbora-city coverage manifest, read from the copy the build bundled."""
    path = bundled_city_coverage_path()
    if not path.is_file():
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_FLEET_INCOMPLETE",
            "the bundled city coverage manifest was not found; the build bundles it "
            "(scripts/bundle_city_coverage.py)",
        )
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return manifest


def _census_envelope(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """The census page inside a served answer.

    The served route answers ``{"ok": true, "result": <the operation's
    answer>, "meta": ...}``, and the operation's answer carries the census
    under ``value``; the read goes through both levels of the served
    contract, never past it (ARBORA-DEPLOY-R019.8).
    """
    result = payload.get("result")
    base = result if isinstance(result, Mapping) else payload
    census = base.get("value")
    return census if isinstance(census, Mapping) else base


def _census_page(payload: Mapping[str, Any]) -> tuple[dict[str, int], str | None]:
    """One census page's per-server tool counts and its next cursor."""
    census = _census_envelope(payload)
    counts = {
        row["server"]: int(row["surfaces"]["tools"]["count"])
        for row in census.get("servers", [])
    }
    return counts, census.get("next_cursor")


def _read_fleet(serving_url: str, op: str, body: Mapping[str, Any]) -> Any:
    """The answer of one fleet read of the serving process."""
    request = urllib.request.Request(  # nosec B310 - loopback http URL built here
        f"{serving_url}/api/v1/ops/{op}",
        data=json.dumps(body).encode(),
        headers={
            "content-type": "application/json",
            # The door asks its own local clients for the secret of the installation.
            "authorization": f"Bearer {bearer_for(serving_url, '')}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as reply:  # nosec B310 - loopback
        return json.loads(reply.read())


def _fetch_census_page(
    serving_url: str, cursor: str | None
) -> tuple[dict[str, int], str | None]:
    """Read one served census page: ``fleet.catalog.list`` in summary mode."""
    body = {"summary": True, "limit": 100} | ({"cursor": cursor} if cursor else {})
    return _census_page(_read_fleet(serving_url, "fleet.catalog.list", body))


def _proven_releases(serving_url: str) -> frozenset[str]:
    """The connectors whose release the serving process has proven (R019.28)."""
    proven: set[str] = set()
    cursor: str | None = ""
    while cursor is not None:
        body = {"limit": 100} | ({"cursor": cursor} if cursor else {})
        page = _census_envelope(_read_fleet(serving_url, "fleet.servers", body))
        rows = page.get("servers", [])
        proven.update(row["name"] for row in rows if row.get("release") == "proven")
        cursor = page.get("next_cursor") or None
    return frozenset(proven)


def _census_walk(serving_url: str) -> Iterator[Mapping[str, int]]:
    """Every census page's counts, following the cursors until the census ends.

    ARBORA-FLEET-R040.3 pages the census at up to 100 servers per page; a
    cursor the census already named ends the read rather than looping.
    """
    cursor: str | None = None
    seen: set[str] = set()
    while True:
        page, cursor = _fetch_census_page(serving_url, cursor)
        yield page
        if not cursor or cursor in seen:
            return
        seen.add(cursor)


def _catalog_tools(serving_url: str) -> dict[str, int]:
    """Tool count per connector of the fleet census, read through the served API."""
    counts: dict[str, int] = {}
    for page in _census_walk(serving_url):
        counts.update(page)
    return counts


def _check_coverage(
    manifest: Mapping[str, Any], profile: ArboraCityFleetProfile
) -> None:
    """``check_fleet_coverage`` of the connector SDK over the descriptors of the profile."""
    try:
        from scion_sdk.fixtures.coverage import FleetCoverageError, check_fleet_coverage
        from scion_sdk.fixtures.fleet import load_descriptors
    except ImportError:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_FLEET_INCOMPLETE",
            "the installed connector SDK has no fixture fleet",
        ) from None
    descriptors = load_descriptors()
    chosen = {e.role: descriptors[e.profile] for e in profile.entries}
    try:
        check_fleet_coverage(manifest, chosen)
    except FleetCoverageError as gap:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_FLEET_INCOMPLETE", f"missing {', '.join(gap.missing)}"
        ) from None


@dataclass(frozen=True)
class StackProbes:
    """What ``up`` reads from the processes it starts; each default is the real read.

    The listener, the HTTP fetch, the one-shot operator commands and the two connector
    reads are the process edges of the stack; the identity of arbora-city is never one.
    """

    listening: Callable[[int], bool] = _listening
    alive: Callable[[int], bool] = _alive
    fetch: Callable[[str], tuple[int | None, str]] = _http_get
    run: Callable[[Sequence[str], Mapping[str, str]], int] = _run_one_shot
    manifest: Callable[[], Mapping[str, Any]] = _city_manifest
    catalog_tools: Callable[[str], Mapping[str, int]] = _catalog_tools
    proven_releases: Callable[[str], frozenset[str]] = _proven_releases
    in_fixture_mode: Callable[[Mapping[str, str]], frozenset[str]] = (
        servers_in_fixture_mode
    )
    packages: Callable[[str | None], Path] = ensure_packages
    timeout_s: float = READY_TIMEOUT_S
    pause_s: float = 1.0
    covered: Callable[[Mapping[str, Any], ArboraCityFleetProfile], None] = (
        _check_coverage
    )


def _await(condition: Callable[[], bool], probes: StackProbes) -> bool:
    deadline = time.monotonic() + probes.timeout_s
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(probes.pause_s)
    return True


def _listens(entry: FixtureEntry, probes: StackProbes) -> bool:
    return _listens_on(entry.port, probes)


def _listens_on(port: int, probes: StackProbes) -> bool:
    return _await(lambda: probes.listening(port), probes)


def fixture_fleet_command(entry: FixtureEntry) -> list[str]:
    """One fixture connector, served from its bundled profile on its own loopback port."""
    return python_command(
        "-m",
        FIXTURE_FLEET_MODULE,
        "serve",
        entry.profile,
        "--port",
        str(entry.port),
    )


def _write_mcp_config(
    config_dir: Path, profile: ArboraCityFleetProfile, keys: ListenerKeys
) -> None:
    """The MCP config the onboarding reads: each connector of the run at its loopback URL."""
    servers = {
        e.server: {
            "url": f"http://{LOOPBACK}:{e.port}/mcp",
            "transport": "streamable-http",
            # The serving process sends nothing to a private address that the entry of
            # the connector does not name.
            "allowed_private_hosts": [LOOPBACK],
            "listener_key_ref": keys.reference(e.server),
        }
        for e in (*profile.entries, *profile.base)
    }
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "mcp_config.json").write_text(json.dumps({"mcpServers": servers}))


def _arbora_city_policy(profile: ArboraCityFleetProfile) -> dict[str, Any]:
    """The policy arbora-city renders for its own start-up work (ARBORA-DEPLOY-R019.11).

    Built from the shipped default policy with one addition: an auto-notify
    ``connector_pack_import`` rule per declared connector, each carrying
    the declared fleet size as its rule-level blast-radius target cap so the
    closed set fits one window, and an end after 24 hours, because a wider cap
    without an end does not apply (ARBORA-IDENTITY-R019.10). The start-up publications of Arbora's own
    schemas and library need no rule: the shipped policy runs them at the
    digests Arbora ships. Every shipped rule, the shipped rate limit, the
    shipped blast-radius caps of every other kind and the approval-required
    default tier are kept, so any other kind or target keeps the shipped hold
    for human approval.
    """
    from arbora.access.action_policy import DEFAULT_POLICY, TIER_AUTO_NOTIFY
    from arbora.access.shipped_publications import PACK_IMPORT_KIND

    fleet_size = len(profile.connectors)
    until = datetime.now(UTC) + timedelta(hours=24)
    return {
        **DEFAULT_POLICY,
        "rules": [
            *(
                {
                    "kind": PACK_IMPORT_KIND,
                    "target": server,
                    "tier": TIER_AUTO_NOTIFY,
                    "blast_radius": {"max_targets": fleet_size, "window_s": 3600},
                    "until": until.isoformat(timespec="seconds"),
                }
                for server in _fleet_names(profile)
            ),
            *DEFAULT_POLICY["rules"],
        ],
    }


def _write_action_policy(config_dir: Path, profile: ArboraCityFleetProfile) -> Path:
    """Write the one policy file (ARBORA-DEPLOY-R019.11) and return its path."""
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / ACTION_POLICY_FILENAME
    path.write_text(json.dumps(_arbora_city_policy(profile)))
    return path


def start_fixture_fleet(
    profile: ArboraCityFleetProfile,
    config_dir: Path,
    launcher: Launcher,
    probes: StackProbes,
    keys: ListenerKeys,
) -> list[int]:
    """Start one fixture connector per profile entry, each on its own loopback port.

    ARBORA-DEPLOY-R019.8: the connectors are the bundled fixture profiles of the connector
    SDK, one process each; the MCP config lists the fleet. A connector that does not
    listen refuses ``ARBORA_CITY_FLEET_INCOMPLETE`` naming it. Registrations are written by the
    onboarding step into the arbora-city store only.
    """
    _write_mcp_config(config_dir, profile, keys)
    pids = [
        launcher(fixture_fleet_command(e), keys.for_connector(e.server))
        for e in profile.entries
    ]
    down = [f"{e.role} (down)" for e in profile.entries if not _listens(e, probes)]
    if down:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_FLEET_INCOMPLETE", ", ".join(down)
        )
    return pids


def start_base_fleet(
    profile: ArboraCityFleetProfile,
    run: BaseRun | None,
    launcher: Launcher,
    probes: StackProbes,
    keys: ListenerKeys,
) -> list[int]:
    """Start each base connector, bounded to its folder; none without a base run (R019.14)."""
    if run is None:
        return []
    prepare(profile.base, run)
    pids = [
        launcher(
            base_command(entry),
            {**base_environment(entry, run), **keys.for_connector(entry.server)},
        )
        for entry in profile.base
    ]
    down = [
        f"{e.server} (down)" for e in profile.base if not _listens_on(e.port, probes)
    ]
    if down:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_FLEET_INCOMPLETE", ", ".join(down)
        )
    return pids


def onboard_command(operation: str, serving_url: str, *flags: str) -> list[str]:
    """One ``arbora-production-ops`` operation against the arbora-city Arbora."""
    return python_command(
        "-m",
        "arbora.mcp_server.production_ops_cli",
        operation,
        "--served-url",
        f"{serving_url}/mcp",
        *flags,
    )


def _census_or_none(serving_url: str, probes: StackProbes) -> Mapping[str, int] | None:
    """One census read; ``None`` while the served API answers ``UNAVAILABLE`` (HTTP 503)."""
    try:
        return probes.catalog_tools(serving_url)
    except urllib.error.HTTPError as error:
        if error.code != 503:
            raise
        return None


def _census_when_ready(
    profile: ArboraCityFleetProfile, serving_url: str, probes: StackProbes
) -> Mapping[str, int]:
    """The fleet census, read within arbora-city's readiness deadline.

    The one-shot onboarding can finish before the serving process's catalog does. While
    it warms, the served API refuses the census (HTTP 503); a catalog that was read during
    the onboarding answers with part of the fleet until the serving process's own pass
    reads the rest. Both are waited out within the probes' deadline (ARBORA-DEPLOY-R019.8).
    The last census is returned, so a connector still absent reads missing.
    """
    census: Mapping[str, int] = {}

    def complete() -> bool:
        nonlocal census
        census = _census_or_none(serving_url, probes) or {}
        return all(census.get(server) for server in profile.connectors)

    if not _await(complete, probes):
        logger.warning("the fleet census is not complete at the deadline")
    return census


def _base_faults(
    profile: ArboraCityFleetProfile, tools: Mapping[str, int], probes: StackProbes
) -> list[str]:
    """Each base connector that the served catalog lacks or that does not listen."""
    missing = [f"{e.server} (missing)" for e in profile.base if not tools.get(e.server)]
    return missing + [
        f"{e.server} (down)" for e in profile.base if not probes.listening(e.port)
    ]


def _refuse_incomplete(faults: Sequence[str]) -> None:
    if faults:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_FLEET_INCOMPLETE", ", ".join(faults)
        )


def _proof_faults(
    profile: ArboraCityFleetProfile, serving_url: str, probes: StackProbes
) -> list[str]:
    """The connectors without a proven release; each of their calls would ask a person."""
    names = frozenset(_fleet_names(profile))
    _await(lambda: names <= probes.proven_releases(serving_url), probes)
    missing = names - probes.proven_releases(serving_url)
    return [f"{name} (release not proven)" for name in sorted(missing)]


def _mode_faults(
    profile: ArboraCityFleetProfile, probes: StackProbes, environment: Mapping[str, str]
) -> list[str]:
    """The listening fixture connectors that do not answer in fixture mode."""
    answering = [e for e in profile.entries if probes.listening(e.port)]
    in_mode = probes.in_fixture_mode(child_environment(environment))
    return [
        f"{e.role} (not fixture mode)" for e in answering if e.server not in in_mode
    ]


def prove_fixture_fleet(
    profile: ArboraCityFleetProfile,
    manifest: Mapping[str, Any],
    serving_url: str,
    probes: StackProbes,
    environment: Mapping[str, str],
) -> None:
    """Prove the onboarded fleet covers the city, or refuse ``ARBORA_CITY_FLEET_INCOMPLETE``.

    ARBORA-DEPLOY-R019.8: ``check_fleet_coverage`` accepts the profiles against the
    manifest, ``fleet.catalog.list`` returns a tool for every profile — waited out
    within the readiness deadline while the serving catalog warms — and each connector
    reports ``fixture_mode: true``. The refusal names each profile that is missing, down or
    not in fixture mode.
    """
    probes.covered(manifest, profile)
    tools = _census_when_ready(profile, serving_url, probes)
    faults = [f"{e.role} (missing)" for e in profile.entries if not tools.get(e.server)]
    faults += [
        f"{e.role} (down)" for e in profile.entries if not probes.listening(e.port)
    ]
    faults += _base_faults(profile, tools, probes)
    faults += _mode_faults(profile, probes, environment)
    _refuse_incomplete(faults)
    _refuse_incomplete(_proof_faults(profile, serving_url, probes))


def start_web_ui(webui_port: int, probes: StackProbes) -> str:
    """Require the live city route on the arbora-city web UI, and return its address.

    ARBORA-DEPLOY-R019.7: the web UI co-service (overstory) starts with the serving process in
    explicit no-auth mode on loopback, and the demo flag of the city route is scrubbed from
    its environment, so the city reads live data. ``up`` fetches ``/apps/city`` and requires a
    success status and the city page shell; anything else refuses
    ``ARBORA_CITY_ROUTE_UNAVAILABLE`` naming the status of the fetch.
    """
    url = f"http://{LOOPBACK}:{webui_port}{CITY_ROUTE}"
    outcome: list[tuple[int | None, str]] = [(None, "")]

    def served() -> bool:
        outcome[0] = probes.fetch(url)
        status, body = outcome[0]
        return status is not None and 200 <= status < 300 and CITY_SHELL_MARKER in body

    if not _await(served, probes):
        status = outcome[0][0]
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_ROUTE_UNAVAILABLE",
            f"{CITY_ROUTE} answered {status if status is not None else 'no status'}",
        )
    return url


DEFAULT_PROBES = StackProbes()


def _origins(profile: ArboraCityFleetProfile) -> dict[str, str]:
    fixtures = {e.server: ORIGIN_FIXTURE for e in profile.entries}
    return fixtures | {e.server: ORIGIN_BASE for e in profile.base}


def arbora_city_health(profile: ArboraCityFleetProfile) -> dict[str, Any]:
    """The arbora-city health read: the mode, and where each connector of the fleet comes from."""
    return {
        "mode": ARBORA_CITY_MODE,
        "fleet": {
            "fixture_only": not profile.base,
            "connectors": sorted(profile.connectors),
            "origins": _origins(profile),
        },
    }


def _fleet_ports(profile: ArboraCityFleetProfile) -> dict[str, int]:
    return {e.server: e.port for e in (*profile.entries, *profile.base)}


def _ports(args: argparse.Namespace, profile: ArboraCityFleetProfile) -> dict[str, int]:
    ports = {
        "engine": args.port or _free_port(),
        "serving": getattr(args, "serving_port", 0) or _free_port(),
        "webui": getattr(args, "webui_port", DEFAULT_WEBUI_PORT),
    }
    return ports | _fleet_ports(profile)


def _checked_binds(
    ports: Mapping[str, int], listener_hosts: Mapping[str, str] | None
) -> dict[str, str]:
    """ARBORA-DEPLOY-R019.5: the bind plan for every listener, before any process starts."""
    hosts = {name: LOOPBACK for name in ports} | dict(listener_hosts or {})
    return bind_plan({name: (hosts[name], port) for name, port in ports.items()})


def _checked_release_index(url: str | None) -> None:
    """ARBORA-DEPLOY-R019.13: refuse an index off loopback before any process starts."""
    from arbora.fleet.release_record import PackageIndex, ReleaseRecordRefused

    if url is None:
        return
    try:
        PackageIndex.on_loopback(url)
    except ReleaseRecordRefused:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_NOT_LOOPBACK", "the release index is not http on loopback"
        ) from None


def _principals(args: argparse.Namespace) -> tuple[Any, ...]:
    pairs = [(args.principal, ARBORA_CITY_TENANTS[0])]
    if args.second_tenant_principal:
        pairs.append((args.second_tenant_principal, ARBORA_CITY_TENANTS[1]))
    return mint_arbora_city_principals(pairs, profile="arbora-city", bind_host=LOOPBACK)


def _record(state: Path, record: Mapping[str, Any]) -> None:
    state.write_text(json.dumps(record))


def _started(pid: int) -> str:
    """When ``pid`` started, or ``""``: a process number alone can belong to another process."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def _add_processes(record: dict[str, Any], state: Path, pids: Sequence[int]) -> None:
    record["processes"] += pids
    record["started"] |= {str(pid): _started(pid) for pid in pids}
    _record(state, record)


def _own_processes(record: Mapping[str, Any]) -> list[int]:
    """The processes the run started, without a number that another process has now."""
    pids = [int(pid) for pid in record.get("processes", [])]
    return [pid for pid in pids if _is_recorded(record, pid)]


def _add_base_work(
    record: dict[str, Any], profile: ArboraCityFleetProfile, base: BaseRun | None
) -> None:
    """Record what removes the work of the base connectors, before one starts (R019.16)."""
    if base is not None:
        record["folders"].append(str(base.folder))
        record["cleanup"] = cleanups(profile.base, base)


def _is_recorded(record: Mapping[str, Any], pid: int) -> bool:
    """False when ``pid`` now names a process that is not the one the run started."""
    then, now = record.get("started", {}).get(str(pid)), _started(pid)
    return not then or not now or then == now


def _onboarding_commands(
    serving_url: str, release_index: str | None
) -> tuple[list[str], list[str]]:
    """The two one-shot passes; only the fleet pass reads a release index."""
    index = ("--arbora-city-release-index", release_index) if release_index else ()
    return (
        onboard_command("provision-semantic-content", serving_url),
        onboard_command("onboard-fleet", serving_url, "--arbora-city", *index),
    )


def _onboard(
    serving_url: str,
    probes: StackProbes,
    environment: Mapping[str, str],
    release_index: str | None,
) -> None:
    """Provision Arbora content and onboard the fleet, before the serving process starts.

    The serving process then finds each release on record and proves it at its first look
    (ARBORA-DEPLOY-R019.28).
    """
    for command in _onboarding_commands(serving_url, release_index):
        if probes.run(command, environment) != 0:
            raise ArboraCityPrincipalRefusal(
                "ARBORA_CITY_FLEET_INCOMPLETE", f"{command[4]} failed; see its output"
            )


def _fleet_names(profile: ArboraCityFleetProfile) -> list[str]:
    return [e.server for e in (*profile.entries, *profile.base)]


def _launch_fleet(
    record: dict[str, Any],
    state: Path,
    fleet: tuple[ArboraCityFleetProfile, StackProbes, Launcher],
    base: BaseRun | None,
    keys: ListenerKeys,
) -> None:
    """Launch the fixture connectors, then the real ones, recording each as it starts."""
    profile, probes, launcher = fleet
    config_dir = state.parent / DEFAULT_CONFIG_DIR
    fixtures = start_fixture_fleet(profile, config_dir, launcher, probes, keys)
    _add_processes(record, state, fixtures)
    real = start_base_fleet(profile, base, launcher, probes, keys)
    _add_processes(record, state, real)


def _prove_running(
    record: Mapping[str, Any], profile: ArboraCityFleetProfile, probes: StackProbes
) -> None:
    """Refuse when a process of this run ended, though its port may answer (R019.24)."""
    names = [*_fleet_names(profile), "arbora"]
    ended = [
        name
        for name, pid in zip(names, record["processes"], strict=True)
        if not (probes.alive(pid) and _is_recorded(record, pid))
    ]
    if ended:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PROCESS_ENDED", ", ".join(ended) + "; see the output above"
        )


def _await_serving(
    record: Mapping[str, Any],
    profile: ArboraCityFleetProfile,
    port: int,
    probes: StackProbes,
) -> None:
    """Wait until the serving process listens; its end, or a deadline, refuses."""
    pid = record["processes"][-1]
    listens = _await(lambda: not probes.alive(pid) or probes.listening(port), probes)
    _prove_running(record, profile, probes)
    if not listens:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_FLEET_INCOMPLETE", "the serving process does not listen"
        )


def _start(
    args: argparse.Namespace,
    engine: LocalEngine,
    launcher: Launcher,
    ports: Mapping[str, int],
    stack: tuple[ArboraCityFleetProfile, Mapping[str, Any], StackProbes],
    base: BaseRun | None,
) -> dict[str, Any]:
    """The work of the ``start`` event: the engine, the fleet, the serving process."""
    profile, manifest, probes = stack
    root = _root(args.root)
    state = root / STATE_FILE
    # The engine keeps files beside its store, so the store has a folder of the run around it.
    run_folder = Path(tempfile.mkdtemp(prefix="run-", dir=root))
    store = run_folder / "store"
    store.mkdir(mode=0o700)
    record: dict[str, Any] = {
        "pid": os.getpid(),
        "started": {str(os.getpid()): _started(os.getpid())},
        "store": str(store),
        "address": None,
        "processes": [],
        "ports": sorted(set(ports.values())),
        "folders": [str(run_folder), str(root / DEFAULT_CONFIG_DIR)],
        "cleanup": [],
    }
    _add_base_work(record, profile, base)
    _record(state, record)
    rendered = render_arbora_city(
        engine_port=ports["engine"],
        webui_port=ports["webui"],
        config_dir=root / DEFAULT_CONFIG_DIR,
    )
    # ARBORA-DEPLOY-R019.11: the one policy file exists before any child starts.
    _write_action_policy(root / DEFAULT_CONFIG_DIR, profile)
    endpoint = engine.ensure(ports["engine"], store, ("--auth-mode", "none"))
    record["address"] = endpoint.address
    _record(state, record)
    keys = ListenerKeys(_fleet_names(profile))
    # With the keys; the summary line names the rendered environment without them.
    environment = {**rendered["environment"], **keys.for_arbora()}
    _launch_fleet(record, state, (profile, probes, launcher), base, keys)
    serving_url = f"http://{LOOPBACK}:{ports['serving']}"
    _onboard(serving_url, probes, environment, getattr(args, "release_index", None))
    serving = launcher(serving_command(ports["serving"]), environment)
    _add_processes(record, state, [serving])
    _await_serving(record, profile, ports["serving"], probes)
    prove_fixture_fleet(profile, manifest, serving_url, probes, environment)
    start_web_ui(ports["webui"], probes)
    _prove_running(record, profile, probes)
    return {
        "address": endpoint.address,
        "serving": f"{LOOPBACK}:{ports['serving']}",
        "webui": rendered["listeners"]["webui"],
        "city": f"http://{LOOPBACK}:{ports['webui']}{CITY_ROUTE}",
        "fleet": _fleet_names(profile),
        "health": arbora_city_health(profile),
        "environment": rendered["environment"],
        "principals": [
            {"principal": p.principal, "tenant": p.tenant, "role": p.role}
            for p in _principals(args)
        ],
    }


def _base_run(
    profile: ArboraCityFleetProfile, root: Path, probes: StackProbes, index: str | None
) -> tuple[ArboraCityFleetProfile, BaseRun | None]:
    """The base connectors of this run; none when their packages can not be fetched now."""
    if not profile.base:
        return profile, None
    try:
        packages = probes.packages(index)
    except PackagesRefused as refused:
        raise ArboraCityPrincipalRefusal(refused.code, refused.detail) from None
    except PackagesUnavailable as missing:
        names = ", ".join(entry.server for entry in profile.base)
        print(f"{missing}; starting without {names}", file=sys.stderr, flush=True)
        return profile.without_base(), None
    return profile, BaseRun(root / BASE_DIR, secrets.token_hex(8), packages)


def _holder_lives(record: Mapping[str, Any]) -> bool:
    pid = int(record.get("pid", 0))
    return _alive(pid) and _is_recorded(record, pid)


def _clean_dead_run(root: Path, engine: LocalEngine, ending: Ending) -> None:
    """End a run whose holding process is gone, or refuse while it lives (R019.16)."""
    record = _stored(root)
    if not record:
        return
    if _holder_lives(record):
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PRINCIPAL_DUPLICATE",
            "an arbora-city is already up; run down first",
        )
    print("cleaning an earlier run that ended early", file=sys.stderr, flush=True)
    run = ArboraCityRun.resume(root)
    _stop(run, root, record, engine, ending)


def up(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    hold: bool = True,
    launcher: Launcher = _launch,
    listener_hosts: Mapping[str, str] | None = None,
    probes: StackProbes = DEFAULT_PROBES,
    ending: Ending | None = None,
) -> dict[str, Any]:
    """Start the engine, the fleet, the serving process and its web UI co-service.

    ARBORA-DEPLOY-R019: the serving process starts in the rendered no-auth
    environment on loopback with the web UI co-service enabled; its PID is
    recorded so ``down`` stops exactly that process. The summary names no secret.
    ARBORA-DEPLOY-R019.5: the bind plan is checked before any process starts.
    ARBORA-DEPLOY-R019.6: the run is a ``ArboraCityRun``; each event is applied only after
    the work it names has succeeded, and a failure while starting applies ``fail``.
    ARBORA-DEPLOY-R019.7 and R019.8: the fixture fleet, the onboarding and the city route.
    ``listener_hosts`` can only name an address for the bind plan to check; the plan
    refuses any that is not loopback, so it never widens a bind.
    ARBORA-DEPLOY-R019.14 to R019.16: the base connectors start beside the fixtures, and a
    dead earlier run is ended first.
    ARBORA-DEPLOY-R019.22: standard output gets one line, the summary, once all of it serves.
    """
    resolve_engine()
    manifest = probes.manifest()
    profile = load_arbora_city_profile(manifest=manifest)
    root = _root(args.root)
    index = getattr(args, "release_index", None)
    _checked_release_index(index)
    _clean_dead_run(root, engine, ending or Ending())
    profile, base = _base_run(profile, root, probes, index)
    profile = on_ports(profile, _free_ports(len(profile.connectors)))
    ports = _ports(args, profile)
    _checked_binds(ports, listener_hosts)
    _principals(args)
    run = ArboraCityRun.resume(root)
    root.mkdir(parents=True, exist_ok=True)
    run.apply(ArboraCityEvent.START)
    try:
        summary = _start(
            args, engine, launcher, ports, (profile, manifest, probes), base
        )
        run.apply(ArboraCityEvent.READY)
    except BaseException:
        run.apply(ArboraCityEvent.FAIL)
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


def _held_elsewhere(record: Mapping[str, Any]) -> bool:
    return bool(record) and record["pid"] != os.getpid() and _holder_lives(record)


def _signalled_holder(record: Mapping[str, Any]) -> bool:
    """True when another live process holds arbora-city and was asked to stop it."""
    if not _held_elsewhere(record):
        return False
    with contextlib.suppress(ProcessLookupError):
        os.kill(int(record["pid"]), signal.SIGTERM)
        return True
    return False


#: How long the teardown proof waits for a stopped process to exit and a port to close.
TEARDOWN_WAIT_S = 30.0

Alive = Callable[[int], bool]
Listening = Callable[[int], bool]


def _remaining(
    record: Mapping[str, Any], alive: Alive, listening: Listening
) -> list[str]:
    """Each process of the record that still runs and each arbora-city port that still listens."""
    return [f"process {pid}" for pid in _own_processes(record) if alive(pid)] + [
        f"port {port}" for port in record.get("ports", []) if listening(int(port))
    ]


@dataclass(frozen=True)
class Ending:
    """How a run is ended: how a process is stopped, what proves it gone, how a cleanup runs."""

    terminate: Terminator = _terminate
    proof: tuple[Alive, Listening] = (_alive, _listening)
    cleanup: Runner = _run_one_shot


def _prove_gone(record: Mapping[str, Any], proof: tuple[Alive, Listening]) -> None:
    """Wait up to :data:`TEARDOWN_WAIT_S` for the record to leave nothing behind.

    ARBORA-DEPLOY-R019.10: a process that still runs or an arbora-city port that still
    listens refuses ``ARBORA_CITY_TEARDOWN_INCOMPLETE``, naming each.
    """
    alive, listening = proof
    deadline = time.monotonic() + TEARDOWN_WAIT_S
    left = _remaining(record, alive, listening)
    while left and time.monotonic() < deadline:
        time.sleep(0.2)
        left = _remaining(record, alive, listening)
    if left:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_TEARDOWN_INCOMPLETE", "still running: " + ", ".join(left)
        )


def _remove_run_folders(record: Mapping[str, Any], cleanup: Runner) -> None:
    """Remove what the run and its connectors made, or refuse naming what is left (R019.16)."""
    left = failed_cleanups(record, cleanup)
    if left:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_TEARDOWN_INCOMPLETE", "not removed: " + ", ".join(left)
        )
    for folder in record.get("folders", []):
        shutil.rmtree(folder, ignore_errors=True)


def _teardown(
    record: Mapping[str, Any],
    engine: LocalEngine,
    ending: Ending,
) -> None:
    """Stop everything last-started first, delete the store, then prove it is gone.

    ARBORA-DEPLOY-R019.16: a base connector's own cleanup runs once its process has ended;
    one that can not finish keeps the record, so the next ``up`` or ``down`` tries again.
    """
    for pid in reversed(_own_processes(record)):
        ending.terminate(pid)
    if record.get("address"):
        engine.stand_down(record["address"])
    if record.get("store"):
        shutil.rmtree(record["store"], ignore_errors=True)
    _prove_gone(record, ending.proof)
    _remove_run_folders(record, ending.cleanup)


def _stored(root: Path) -> dict[str, Any]:
    state = root / STATE_FILE
    record: dict[str, Any] = json.loads(state.read_text()) if state.exists() else {}
    return record


def _begin_stop(run: ArboraCityRun) -> None:
    """Take a run to ``Stopping``; one that was killed while starting has failed first."""
    if run.state is ArboraCityState.STARTING:
        run.apply(ArboraCityEvent.FAIL)
    if run.state is not ArboraCityState.STOPPING:
        run.apply(ArboraCityEvent.STOP)


def _stop(
    run: ArboraCityRun,
    root: Path,
    record: Mapping[str, Any],
    engine: LocalEngine,
    ending: Ending,
) -> bool:
    _begin_stop(run)
    try:
        _teardown(record, engine, ending)
        (root / STATE_FILE).unlink(missing_ok=True)
    except BaseException:
        run.apply(ArboraCityEvent.FAIL)
        raise
    run.apply(ArboraCityEvent.STOPPED)
    (root / RUN_STATE_FILE).unlink(missing_ok=True)
    return True


def down(
    args: argparse.Namespace,
    engine: LocalEngine,
    *,
    terminate: Terminator = _terminate,
    proof: tuple[Alive, Listening] = (_alive, _listening),
    cleanup: Runner = _run_one_shot,
) -> bool:
    """Stop the holding process, the processes ``up`` launched, and the engine; delete the store.

    ARBORA-DEPLOY-R019.6: on an ``Idle`` run it prints that nothing runs and applies no
    event. Otherwise it applies ``stop``, does the teardown, then applies ``stopped``;
    a teardown that fails applies ``fail``.
    """
    root = _root(args.root)
    run = ArboraCityRun.resume(root)
    record = _stored(root)
    if run.state is ArboraCityState.IDLE and not record:
        print("nothing runs", flush=True)
        return False
    if _signalled_holder(record):
        return True
    return _stop(run, root, record, engine, Ending(terminate, proof, cleanup))


def main(argv: Sequence[str] | None, engine: LocalEngine) -> int:
    args = _arguments(argv)
    try:
        if args.command == "up":
            up(args, engine)
        else:
            down(args, engine)
    except (ArboraCityPrincipalRefusal, ArboraCityTransitionRefused) as refusal:
        print(str(refusal), file=sys.stderr)
        return 2
    return 0
