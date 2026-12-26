"""Arbora composition adapters for gateway and supervised co-services."""

from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import contextlib
import contextvars
import dataclasses
import errno
import json
import logging
import os
import re
import signal
import socket
import subprocess  # nosec B404 - the one place that starts the local engine
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from enum import StrEnum
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from arbora.access.action_policy import ActionPolicies
from arbora.browser_control.browser_state import BrowserState
from arbora.core.environment import inherited_environment, read_env
from arbora.core.settings import RuntimeConfig
from arbora.fleet.state import FleetState
from arbora.gateway.state import GatewayState
from arbora.mcp_server import runtime
from arbora.mcp_server.host_caches import HostCaches, ToolTable
from arbora.mcp_server.hosted_invocation import HostedInvocation
from arbora.mcp_server.served_engine import EngineAttachments
from arbora.mcp_server.webui_mcp_delegation import webui_mcp_delegation_helpers
from arbora.messaging.intake import configured_platforms, start_messaging_intake
from arbora.messaging.memory_webhooks import start_memory_webhook_pump
from arbora.observability.state import Telemetry
from arbora.security.error_surface import carry_errors
from arbora.webui_host import run_web_ui
from arbora.webui_host.confirm_page import can_serve_page, run_confirm_page
from arbora.webui_host.webui_co_service import WebParts

logger = logging.getLogger(__name__)

_MAX_RESTARTS = 5
_RESTART_WINDOW_SECONDS = 300.0
_MAX_BACKOFF_SECONDS = 30.0
_DEFAULT_PROBE_TIMEOUT_S = 2.0
_MAX_PORT = 65535


class EngineRefusal(RuntimeError):
    """A typed refusal of the engine lifecycle; ``code`` is the stable name."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.detail = message


class EngineEndpointError(EngineRefusal, ValueError):
    """The engine endpoint text is empty or malformed."""


@dataclasses.dataclass(frozen=True)
class EngineEndpoint:
    """Where one engine listens: a Unix socket path or a ``host:port`` address."""

    kind: Literal["unix", "tcp", "tls"]
    address: str

    def client_kwargs(self) -> dict[str, Any]:
        """The keyword arguments the engine client connects with.

        An address without a scheme leaves the encryption to the client's own settings;
        ``tls://`` demands it.
        """
        forms: dict[str, dict[str, Any]] = {
            "unix": {"socket_path": self.address},
            "tcp": {"tcp_addr": self.address},
            "tls": {"tcp_addr": self.address, "tls": True},
        }
        return forms[self.kind]


def _malformed(text: str, why: str) -> EngineEndpointError:
    return EngineEndpointError(
        "ENGINE_ENDPOINT_MALFORMED", f"engine endpoint {text!r} is malformed: {why}"
    )


def _network_kind(value: str) -> tuple[Literal["tcp", "tls"], str]:
    """Whether the address demands encryption, and the address without its scheme."""
    if value.startswith("tls://"):
        return "tls", value.removeprefix("tls://")
    return "tcp", value.removeprefix("tcp://")


def parse_engine_endpoint(text: Any) -> EngineEndpoint:
    """Parse one engine endpoint.

    Accepts ``unix:///abs/path``, an absolute path, ``tcp://host:port``,
    ``tls://host:port`` (an encrypted connection) and ``host:port``. Raises
    :class:`EngineEndpointError` with ``ENGINE_ENDPOINT_EMPTY`` or
    ``ENGINE_ENDPOINT_MALFORMED``.
    """
    value = str(text or "").strip()
    if not value:
        raise EngineEndpointError(
            "ENGINE_ENDPOINT_EMPTY", "the engine endpoint is empty"
        )
    if value.startswith("unix://"):
        value = value.removeprefix("unix://")
        if not value.startswith("/"):
            raise _malformed(value, "a socket path must be absolute")
    if value.startswith("/"):
        return EngineEndpoint("unix", value)
    kind, hostport = _network_kind(value)
    host, separator, port = hostport.rpartition(":")
    if "/" in hostport or not separator or not host:
        raise _malformed(value, "expected host:port or an absolute socket path")
    if not port.isascii() or not port.isdigit() or not 1 <= int(port) <= _MAX_PORT:
        raise _malformed(value, f"the port must be 1 to {_MAX_PORT}")
    return EngineEndpoint(kind, f"{host}:{int(port)}")


class EngineState(StrEnum):
    """Whether an engine answered its health probe at the endpoint."""

    RUNNING = "running"
    ABSENT = "absent"


@dataclasses.dataclass(frozen=True)
class EngineProbe:
    """What a probe found: ``running`` (the engine answered) or ``absent``."""

    state: EngineState
    #: The engine version from its ``Health`` reply, when it gave one.
    version: str | None = None


HealthReader = Callable[[EngineEndpoint, float], Awaitable[Mapping[str, Any]]]


async def _engine_health(
    endpoint: EngineEndpoint, timeout_s: float
) -> Mapping[str, Any]:
    """Call the engine ``Health`` method over a local anonymous transport."""
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        **endpoint.client_kwargs(),
        auth_mode="none",
        connect_timeout=timeout_s,
        timeout=timeout_s,
    )
    try:
        return await client.health()
    finally:
        await client.close()


def _reachable(endpoint: EngineEndpoint, timeout_s: float) -> bool:
    """True when the transport accepts a connection within ``timeout_s``."""
    try:
        if endpoint.kind == "unix":
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout_s)
                sock.connect(endpoint.address)
            return True
        host, _, port = endpoint.address.rpartition(":")
        with socket.create_connection((host.strip("[]"), int(port)), timeout_s):
            return True
    except OSError:
        return False


def probe_engine(
    endpoint: EngineEndpoint,
    timeout_s: float | None = None,
    *,
    health: HealthReader | None = None,
) -> EngineProbe:
    """Report whether an engine answers on ``endpoint``. Never starts anything.

    The probe opens the transport, then calls the engine ``Health`` method. An
    engine that answers with a refusal still counts as running. A transport
    that refuses, or a reply later than ``timeout_s``, counts as absent.

    The probe proves neither encryption nor the identity of the engine, and it
    sends no credential.
    """
    timeout = _DEFAULT_PROBE_TIMEOUT_S if timeout_s is None else float(timeout_s)
    if not _reachable(endpoint, timeout):
        return EngineProbe(EngineState.ABSENT)
    reader = health or _engine_health

    def ask() -> Mapping[str, Any]:
        return asyncio.run(asyncio.wait_for(reader(endpoint, timeout), timeout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:
        try:
            reply = worker.submit(carry_errors(ask)).result()
        except (TimeoutError, OSError):
            return EngineProbe(EngineState.ABSENT)
        except Exception:  # an engine refusal is still an answer
            logger.debug("engine answered the probe with a refusal", exc_info=True)
            return EngineProbe(EngineState.RUNNING)
    version = reply.get("version") if isinstance(reply, Mapping) else None
    return EngineProbe(EngineState.RUNNING, str(version) if version else None)


@dataclasses.dataclass(frozen=True)
class CompositionPlan:
    """Arbora-owned decision about optional co-services."""

    messaging_platforms: tuple[str, ...] = ()
    web_ui_enabled: bool = False
    messaging_intake_enabled: bool = False
    #: Configured platforms the operator enabled for inbound intake.
    intake_platforms: tuple[str, ...] = ()

    @property
    def messaging_configured(self) -> bool:
        return bool(self.messaging_platforms)

    @property
    def messaging_intake_configured(self) -> bool:
        return bool(self.intake_platforms) and self.messaging_intake_enabled

    def co_service_names(self) -> tuple[str, ...]:
        """Names of co-services this composition would bring up (any backend)."""
        names: list[str] = []
        if self.messaging_intake_configured:
            names.append("messaging")
        if self.web_ui_enabled:
            names.append("overstory")
        return tuple(names)


def _explicitly_true(value: Any) -> bool:
    """True only for an explicit true value; the string ``"false"`` is false."""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def detect_composition(
    engine: Any = None,
    *,
    settings: RuntimeConfig,
    messaging_intake_enabled: bool | None = None,
    served_network: bool = False,
) -> CompositionPlan:
    """Read optional co-service intent without starting background work.

    Single Telegram/messaging owner (root cause of the ``getUpdates`` 409
    conflict loop): only the gateway daemon process (``KG_DAEMON_ROLE=host``,
    ``arbora.gateway.daemon``) may ever start inbound polling. Every other
    entry point — the main MCP server, CLI, one-shot scripts — runs as
    ``KG_DAEMON_ROLE=client`` and stays send-only regardless of the
    ``MESSAGING_INTAKE_ENABLED`` deployment flag. A present ``TELEGRAM_BOT_TOKEN``
    alone must never decide pollership, so this role check is ANDed with the
    explicit flag rather than substituting for it.

    The served network host (``served_network``: the ``streamable-http``
    deployment container) is the channel gateway too (ARBORA-MESSAGING-R007):
    with the explicit flag it may enter intake, and the engine's per-channel
    WorkItem lease still admits exactly one poller per channel identity.
    """
    from scion_sdk.config import csv_values

    config = settings

    is_gateway_daemon_role = str(read_env("KG_DAEMON_ROLE", "client")).strip() == "host"
    platforms = configured_platforms(engine)
    # Intake is enabled per platform: credentials alone never open a poller.
    enabled = set(csv_values(read_env("MESSAGING_INTAKE_PLATFORMS")))
    return CompositionPlan(
        messaging_platforms=platforms,
        intake_platforms=tuple(p for p in platforms if p in enabled),
        web_ui_enabled=bool(getattr(config, "enable_web_ui", False)),
        messaging_intake_enabled=_explicitly_true(messaging_intake_enabled)
        and (is_gateway_daemon_role or served_network),
    )


#: Below the ports that Linux (from 32768) and macOS and Windows (from 49152) give to
#: outgoing connections: any of those can hold a port for a moment (ARBORA-DEPLOY-R018.11).
DEFAULT_ENGINE_PORT = 27980


@dataclasses.dataclass(frozen=True)
class LocalEngineConfig:
    """The local engine lifecycle settings (ARBORA-DEPLOY-R018 config keys)."""

    port: int = DEFAULT_ENGINE_PORT
    start_timeout_s: float = 60.0
    probe_timeout_s: float = 2.0
    idle_shutdown_s: int = 300
    stop_grace_s: float = 10.0
    #: The engine binary; ``None`` uses the one the engine wheel packages.
    binary: str | None = None
    #: The persist directory; ``None`` uses ``<user data dir>/engine``.
    persist_dir: Path | None = None
    #: Extra engine arguments, for example the explicit local no-auth mode.
    extra_args: tuple[str, ...] = ()
    #: Extra engine environment, for example the bound connector-pack importer.
    extra_env: Mapping[str, str] = dataclasses.field(default_factory=dict)

    @property
    def endpoint(self) -> EngineEndpoint:
        return EngineEndpoint("tcp", f"127.0.0.1:{self.port}")

    @property
    def without_secret(self) -> bool:
        """Whether the engine admits everybody who reaches its port."""
        return "--auth-mode" in self.extra_args and "none" in self.extra_args


_RANGES: Mapping[str, tuple[float, float]] = MappingProxyType(
    {
        "ENGINE_LOCAL_PORT": (1024, 65535),
        "ENGINE_START_TIMEOUT_S": (5, 7200),
        "ENGINE_PROBE_TIMEOUT_S": (0.1, 30),
        "ENGINE_IDLE_SHUTDOWN_S": (30, 86400),
        "ENGINE_STOP_GRACE_S": (1, 1800),
    }
)


def _ranged(name: str, default: float) -> float:

    raw = read_env(name, default)
    low, high = _RANGES[name]
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = float("nan")
    if not low <= value <= high:
        raise EngineRefusal(
            "ENGINE_CONFIG_INVALID", f"{name} must be a number from {low:g} to {high:g}"
        )
    return value


def local_engine_config(settings: RuntimeConfig, **overrides: Any) -> LocalEngineConfig:
    """The lifecycle settings from the environment; ``overrides`` win."""
    anonymous = settings.arbora_auth_mode == "none"
    base = LocalEngineConfig(
        extra_args=("--auth-mode", "none") if anonymous else (),
        extra_env=_anonymous_importer_env() if anonymous else {},
        port=int(_ranged("ENGINE_LOCAL_PORT", DEFAULT_ENGINE_PORT)),
        start_timeout_s=_ranged("ENGINE_START_TIMEOUT_S", 60),
        probe_timeout_s=_ranged("ENGINE_PROBE_TIMEOUT_S", 2),
        idle_shutdown_s=int(_ranged("ENGINE_IDLE_SHUTDOWN_S", 300)),
        stop_grace_s=_ranged("ENGINE_STOP_GRACE_S", 10),
        binary=str(read_env("MEDULLA_BIN", "") or "") or None,
    )
    return dataclasses.replace(base, **overrides)


def configured_engine_address(settings: RuntimeConfig) -> str:
    """The first ``GRAPH_SERVICE_ENDPOINTS`` entry, or ``""`` when none is set."""
    entries = (str(item).strip() for item in settings.graph_service_endpoints or ())
    return next((entry for entry in entries if entry), "")


def served_engine_address(settings: RuntimeConfig) -> str:
    """The address of the engine this host serves: the configured one, else its own.

    Every part of the host that needs the address reads it here, so an engine
    arbora started is used exactly like a configured one (ARBORA-HOST-R047.1).
    """
    return (
        configured_engine_address(settings)
        or f"tcp://{local_engine_config(settings).endpoint.address}"
    )


#: Written before each start, so that the words of an earlier engine are not quoted.
_START_MARK = b"--- arbora starts the engine ---\n"
_LOG_TAIL = 64 * 1024
#: A long unbroken word can be a key of any kind; the words of an error are shorter.
_KEY_LIKE = re.compile(r"[A-Za-z0-9_+=-]{24,}")
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")

_OTHER_STORE = "ENGINE_STORE_DIFFERS"
_PORT_TAKEN = "ENGINE_PORT_TAKEN"
#: Refusals that already name the setting that solves them.
_COMPLETE = (_OTHER_STORE, _PORT_TAKEN)


def start_local_engine(
    settings: RuntimeConfig, attachments: EngineAttachments
) -> EngineEndpoint:
    """Attach to this host's own engine; a failure names the two settings that help."""
    try:
        return ensure_local_engine(local_engine_config(settings), attachments)
    except EngineRefusal as refused:
        raise _with_the_settings_that_help(refused) from refused.__cause__


def _with_the_settings_that_help(refused: EngineRefusal) -> EngineRefusal:
    if refused.code in _COMPLETE:
        return refused
    return EngineRefusal(
        refused.code,
        f"{refused.detail}. No engine address is set, so arbora starts the engine "
        "itself, and that failed. Set GRAPH_SERVICE_ENDPOINTS to a running engine, "
        "or MEDULLA_BIN to the engine program arbora may start",
    )


def _anonymous_importer_env() -> dict[str, str]:
    """Bind Arbora's own content pack import to the explicit no-auth principal.

    The provisioned connector set is runtime-determined — one connector per
    installed content-declaring package (ARBORA-DEPLOY-R018.9 binds
    connector-pack import to the no-auth principal) — so the binding is the
    engine's ``*`` fallback, the same form the deployment path uses, rather
    than a name enumeration that a newly installed package outgrows.
    """
    from arbora.security.anonymous import PRINCIPAL

    return {"MEDULLA_CONNECTOR_PACK_IMPORTERS": f"*={PRINCIPAL}"}


def _persist_dir(config: LocalEngineConfig) -> Path:
    if config.persist_dir is not None:
        return config.persist_dir
    import platformdirs

    return Path(platformdirs.user_data_dir("arbora")) / "engine"


def _open_store_mark(config: LocalEngineConfig) -> Path:
    """The file beside the store that exists until the store is known to be closed.

    It lies outside the store, whose files belong to the engine, and on the same disk,
    so it survives a host that ends arbora and its engine before the store is closed.
    """
    persist = _persist_dir(config)
    return persist.with_name(f"{persist.name}.open")


def _engine_binary(config: LocalEngineConfig) -> str:
    """The engine executable, or an ``ENGINE_BINARY_MISSING`` refusal."""
    if config.binary:
        path = Path(config.binary).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        raise EngineRefusal(
            "ENGINE_BINARY_MISSING", "MEDULLA_BIN does not name an executable file"
        )
    try:
        from medulla.server_binary import resolve_server_binary

        return resolve_server_binary()
    except Exception as exc:
        raise EngineRefusal(
            "ENGINE_BINARY_MISSING", "no engine binary: install a medulla wheel"
        ) from exc


def _check_launch_contract(binary: str) -> None:
    """Refuse a binary that cannot stop itself when idle."""
    try:
        help_text = subprocess.run(  # noqa: S603  # nosec B603 - fixed argv
            [binary, "--help"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise EngineRefusal(
            "ENGINE_LAUNCH_CONTRACT_INVALID", "the engine binary cannot report --help"
        ) from exc
    if "--idle-shutdown-secs" not in help_text:
        raise EngineRefusal(
            "ENGINE_LAUNCH_CONTRACT_INVALID",
            "the engine binary lacks --idle-shutdown-secs",
        )


@dataclasses.dataclass
class _Attachment:
    """One endpoint this process is attached to, with its shared client lock."""

    endpoint: EngineEndpoint
    config: LocalEngineConfig
    lock_fd: int
    process: subprocess.Popen[bytes] | None = None


def _take_client_lock(endpoint: EngineEndpoint) -> int:
    from arbora.deployment import engine_lock, file_lock

    fd = os.open(
        str(engine_lock.engine_clients_lock_path(endpoint.address)),
        os.O_RDWR | os.O_CREAT,
        0o644,
    )
    try:
        file_lock.lock_shared_nb(fd)
    except OSError:
        # A peer is standing the engine down right now; wait for its verdict.
        file_lock.lock_shared(fd)
    return fd


def _store_id(config: LocalEngineConfig) -> str:
    """Names the store of this installation without its path."""
    import hashlib

    path = str(_persist_dir(config).resolve())
    return hashlib.sha256(path.encode()).hexdigest()[:16]


def _write_marker(
    endpoint: EngineEndpoint, config: LocalEngineConfig, pid: int
) -> None:
    from arbora.deployment import engine_lock

    engine_lock.engine_marker_path(endpoint.address).write_text(
        json.dumps(
            {
                "pid": pid,
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "store": _store_id(config),
            }
        )
    )


def _refuse_other_store(endpoint: EngineEndpoint, config: LocalEngineConfig) -> None:
    """Refuse an engine that is not known to hold the store of this installation.

    Attaching would mix the records of two installations (ARBORA-DEPLOY-R018.4). With a
    secret, the engine itself refuses a stranger. Without sign-in there is none, so only
    the marker proves it: it lies in a folder of this user, and it must name the live
    engine and, since the release that writes it, the store.
    """
    from arbora.deployment import engine_lock

    marker = engine_lock.engine_marker_path(endpoint.address)
    proven = not config.without_secret
    try:
        store = json.loads(marker.read_text()).get("store") or _store_id(config)
        if config.without_secret:
            proven = _owned_pid(endpoint, marker) > 0
    except (OSError, ValueError, AttributeError, EngineRefusal):
        store = _store_id(config)
    if proven and store == _store_id(config):
        return
    raise EngineRefusal(
        _OTHER_STORE,
        f"the engine on {endpoint.address} does not belong to this installation, so its"
        " data is not used. Set ENGINE_LOCAL_PORT to a free port, so that arbora starts"
        " its own engine, or GRAPH_SERVICE_ENDPOINTS to use that one on purpose",
    )


def _wait_until_closed(endpoint: EngineEndpoint, config: LocalEngineConfig) -> None:
    """Wait for the last engine, which holds its store until it has closed it.

    A second engine on the same store would refuse at once, and its refusal does not say
    that waiting helps.
    """
    from arbora.deployment import engine_lock

    marker = engine_lock.engine_marker_path(endpoint.address)
    try:
        pid = _owned_pid(endpoint, marker)
    except EngineRefusal:
        return  # no earlier engine of this host is left
    logger.warning("waiting for the engine (pid %s) that still closes its store", pid)
    if not _ended_within(config.start_timeout_s, pid, None):
        raise EngineRefusal(
            "ENGINE_START_TIMEOUT",
            f"the last engine (pid {pid}) is still closing its store",
        )


def _mark_store_open(config: LocalEngineConfig) -> None:
    """Set the mark, and say so when the last engine left it behind."""
    mark = _open_store_mark(config)
    if mark.exists():
        logger.warning(
            "the last engine on this store was not seen to close it cleanly;"
            " the engine recovers the store while it starts"
        )
    mark.touch()


def _backup_folder(persist: Path) -> Path:
    """The folder beside the store that ``ops.backup`` writes to; private to this user.

    The engine takes a backup only into a private folder that exists (ARBORA-OPS-R024.5).
    """
    folder = persist.with_name(f"{persist.name}-backups")
    folder.mkdir(mode=0o700, exist_ok=True)
    folder.chmod(0o700)
    return folder


def _spawn_engine(
    endpoint: EngineEndpoint, config: LocalEngineConfig
) -> subprocess.Popen[bytes]:
    """Start the engine once, under the spawn guard, and record ownership."""
    from arbora.deployment import engine_lock
    from arbora.observability.gateway_metrics import ENGINE_SPAWNS

    binary = _engine_binary(config)
    _check_launch_contract(binary)
    _wait_until_closed(endpoint, config)
    persist = _persist_dir(config)
    persist.mkdir(parents=True, exist_ok=True)
    command = [
        binary,
        "--tcp-only",
        "--tcp-addr",
        endpoint.address,
        "--persist-dir",
        str(persist),
        "--idle-shutdown-secs",
        str(config.idle_shutdown_s),
        *config.extra_args,
    ]
    _mark_store_open(config)
    with open(engine_lock.engine_log_path(endpoint.address), "ab") as log:
        log.write(_START_MARK)
        log.flush()
        process = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argv
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={
                "MEDULLA_BACKUP_ROOT": str(_backup_folder(persist)),
                **inherited_environment(),
                **config.extra_env,
            },
        )
    ENGINE_SPAWNS.inc()
    _write_marker(endpoint, config, process.pid)
    logger.info(
        "started the local engine (pid %s) on %s", process.pid, endpoint.address
    )
    return process


def _port_is_taken(port: int) -> bool:
    """Whether another program holds the port, as a server or for a connection."""
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as refused:
            return refused.errno == errno.EADDRINUSE
    return False


def _quoted(said: str) -> str:
    return f' and said "{said}"' if said else ""


def _last_words(endpoint: EngineEndpoint) -> str:
    """What the engine said last about its own fault, without any secret in it.

    The log is shared by every start on this address, so only the text after the last
    mark counts. An engine that names no error is quoted with its last line.
    """
    from arbora.api.invoke.screening import default_output_redactor
    from arbora.deployment import engine_lock

    path = engine_lock.engine_log_path(endpoint.address)
    if not path.exists():
        return ""
    with path.open("rb") as log:
        log.seek(max(0, log.seek(0, os.SEEK_END) - _LOG_TAIL))
        text = log.read().rpartition(_START_MARK)[2].decode(errors="replace")
    lines = [_COLOUR.sub("", line).strip() for line in text.splitlines()]
    named = [line for line in lines if line.startswith("error:")]
    said = next(iter([*named, *filter(None, reversed(lines))]), "")
    return _KEY_LIKE.sub("[redacted]", str(default_output_redactor(said)[0]))[:300]


def _ended_early(endpoint: EngineEndpoint, status: int) -> EngineRefusal:
    """Why an engine that arbora started ended before it answered."""
    port = int(endpoint.address.rpartition(":")[2])
    if _port_is_taken(port):
        return EngineRefusal(
            _PORT_TAKEN,
            f"another program uses port {port}, so the engine could not start there."
            " Set ENGINE_LOCAL_PORT to a free port",
        )
    return EngineRefusal(
        "ENGINE_START_TIMEOUT",
        f"the engine exited with status {status} while starting"
        f"{_quoted(_last_words(endpoint))}",
    )


def _wait_until_running(
    endpoint: EngineEndpoint,
    config: LocalEngineConfig,
    process: subprocess.Popen[bytes],
) -> None:
    deadline = time.monotonic() + config.start_timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise _ended_early(endpoint, process.returncode)
        if probe_engine(endpoint, config.probe_timeout_s).state == EngineState.RUNNING:
            return
        time.sleep(0.2)
    raise EngineRefusal(
        "ENGINE_START_TIMEOUT",
        f"the engine did not answer within {config.start_timeout_s:g} seconds",
    )


def _end_child(process: subprocess.Popen[bytes], grace_s: float, marker: Path) -> None:
    """Stop the process within ``grace_s``, then remove its marker.

    An engine that needs longer keeps its marker and closes its store by itself.
    """
    try:
        process.terminate()
        process.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        logger.error("the engine (pid %s) is still stopping", process.pid)
        return
    except OSError:
        pass
    with contextlib.suppress(OSError):
        marker.unlink()


def _abandon(
    endpoint: EngineEndpoint,
    config: LocalEngineConfig,
    process: subprocess.Popen[bytes],
) -> None:
    """End an engine that did not start; the refusal that names why stays the error."""
    from arbora.deployment import engine_lock

    marker = engine_lock.engine_marker_path(endpoint.address)
    _end_child(process, config.stop_grace_s, marker)


def ensure_local_engine(
    config: LocalEngineConfig, attachments: EngineAttachments
) -> EngineEndpoint:
    """Return the loopback engine endpoint, starting an engine only when none answers.

    Every process attaches by holding a shared lock on the endpoint's client
    lock for its life. Only a process that finds no engine starts one, under
    the per-endpoint spawn guard, and it alone writes the owner marker. On exit
    the last client out stops an engine this host started
    (:func:`stand_down_engine`).
    """
    from arbora.deployment import engine_lock

    endpoint = config.endpoint
    with attachments.lock:
        if endpoint.address in attachments.attached:
            return endpoint
        fd = _take_client_lock(endpoint)
        attachment = _Attachment(endpoint, config, fd)
        try:
            if (
                probe_engine(endpoint, config.probe_timeout_s).state
                != EngineState.RUNNING
            ):
                with engine_lock.engine_spawn_guard(endpoint.address) as sole:
                    if (
                        probe_engine(endpoint, config.probe_timeout_s).state
                        != "running"
                    ):
                        if not sole:
                            holder = engine_lock.engine_lock_holder(endpoint.address)
                            raise EngineRefusal(
                                "ENGINE_SPAWN_GUARD_BUSY",
                                "a peer is starting the engine"
                                f" (pid {(holder or {}).get('pid', '?')})",
                            )
                        attachment.process = _spawn_engine(endpoint, config)
                        attachments.spawned += 1
                        try:
                            _wait_until_running(endpoint, config, attachment.process)
                        except BaseException:
                            _abandon(endpoint, config, attachment.process)
                            raise
            _refuse_other_store(endpoint, config)
        except BaseException:
            _release_client_lock(fd)
            raise
        attachments.attached[endpoint.address] = attachment
        if len(attachments.attached) == 1:
            atexit.register(_stand_down_all, attachments)
    return endpoint


def _version_key(text: str) -> tuple[int, ...] | None:
    """A comparable key for a plain dotted release version, else ``None``."""
    match = re.match(r"^\s*v?(\d+(?:\.\d+)*)", str(text))
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def engine_version_floor() -> tuple[int, ...] | None:
    """The lowest engine version this release serves, from its own package metadata."""
    from importlib import metadata

    try:
        requirements = metadata.requires("arbora") or []
    except metadata.PackageNotFoundError:
        return None
    floors = [
        key
        for text in requirements
        if (
            match := re.match(
                r"^medulla\s*(?:==|>=|~=)\s*([0-9][0-9.]*)\s*(?:;|$)", text.strip()
            )
        )
        and (key := _version_key(match.group(1)))
    ]
    return min(floors) if floors else None


def attach_reused_engine(
    endpoint: EngineEndpoint, probe_timeout_s: float | None = None
) -> EngineProbe:
    """Attach to an engine the operator chose to reuse; never start a replacement.

    A dead endpoint refuses ``REUSE_UNREACHABLE`` and an engine older than the
    floor refuses ``REUSE_INCOMPATIBLE``. Neither starts anything.
    """
    import hashlib

    digest = hashlib.sha256(endpoint.address.encode()).hexdigest()[:16]
    probe = probe_engine(endpoint, probe_timeout_s)
    if probe.state != EngineState.RUNNING:
        raise EngineRefusal(
            "REUSE_UNREACHABLE", f"the reused engine {digest} does not answer"
        )
    floor = engine_version_floor()
    found = _version_key(probe.version) if probe.version else None
    if floor is not None and found is not None and found < floor:
        raise EngineRefusal(
            "REUSE_INCOMPATIBLE",
            f"the reused engine {digest} is {probe.version}; this release needs"
            f" {'.'.join(map(str, floor))}",
        )
    logger.info("attached to the reused engine %s", digest)
    return probe


_CREDENTIAL_SETTINGS = ("GRAPH_SERVICE_AUTH_SECRET", "MEDULLA_SIGNER_KEYS_JSON")


def is_remote_engine(endpoint: EngineEndpoint) -> bool:
    """True for a network endpoint whose host is not loopback."""
    if endpoint.kind == "unix":
        return False
    import ipaddress

    host = endpoint.address.rpartition(":")[0].strip("[]")
    if host == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def require_remote_engine_credential(endpoint: EngineEndpoint) -> None:
    """Refuse a remote engine that has no engine credential configured.

    A configured endpoint never starts a local engine. A remote one also needs
    the engine admission credential the deployment sets (see
    ``setup-config engine-admission``); without it Arbora refuses.
    """

    if is_remote_engine(endpoint) and not any(
        str(read_env(name, "") or "").strip() for name in _CREDENTIAL_SETTINGS
    ):
        raise EngineRefusal(
            "ENGINE_CREDENTIAL_MISSING",
            "a remote engine needs the engine admission credential",
        )


def _release_client_lock(fd: int) -> None:
    from arbora.deployment import file_lock

    file_lock.unlock(fd)
    try:
        os.close(fd)
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not _is_zombie(pid)


def _is_zombie(pid: int) -> bool:
    """Whether ``pid`` ended and only waits for its parent, which still has the pid."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    except OSError:
        return False  # no /proc on this platform: the pid is the evidence
    return state[:1] == ["Z"]


def stand_down_engine(endpoint: EngineEndpoint, attachments: EngineAttachments) -> bool:
    """Release this process's client lock; stop the engine when it owns the last one.

    Returns True when this call stopped the engine. The engine is stopped only
    when no other client holds the client lock and the owner marker exists.
    Otherwise it is left running.
    """
    from arbora.deployment import engine_lock, file_lock

    with attachments.lock:
        attachment = attachments.attached.pop(endpoint.address, None)
    if attachment is None:
        return False
    _release_client_lock(attachment.lock_fd)
    fd = os.open(
        str(engine_lock.engine_clients_lock_path(endpoint.address)),
        os.O_RDWR | os.O_CREAT,
        0o644,
    )
    try:
        try:
            file_lock.lock_exclusive_nb(fd)
        except OSError:
            return False  # another client remains
        marker = engine_lock.engine_marker_path(endpoint.address)
        if not marker.exists():
            return False
        return _stop_marked_engine(endpoint, attachment, marker)
    finally:
        file_lock.unlock(fd)
        os.close(fd)


def _owned_pid(endpoint: EngineEndpoint, marker: Path) -> int:
    """The pid of the engine this host started, or an ``OWNERSHIP_UNKNOWN`` refusal.

    An unreadable marker, a pid that is gone, or a process that does not
    carry this endpoint on its command line is not proof of ownership, so the
    caller never signals it.
    """

    def unknown(why: str) -> EngineRefusal:
        return EngineRefusal(
            "OWNERSHIP_UNKNOWN",
            f"refusing to stop the engine on {endpoint.address}: {why}",
        )

    try:
        pid = int(json.loads(marker.read_text())["pid"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise unknown("the owner marker is unreadable") from exc
    if pid <= 1 or not _pid_alive(pid):
        raise unknown("the marked process is gone")
    try:
        command_line = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return pid  # no /proc on this platform: the live pid is the evidence
    if endpoint.address.encode() not in command_line:
        raise unknown("the marked process is not this engine")
    return pid


def _stop_marked_engine(
    endpoint: EngineEndpoint, attachment: _Attachment, marker: Path
) -> bool:
    pid = _owned_pid(endpoint, marker)
    process = attachment.process
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        marker.unlink(missing_ok=True)
        return False
    if not _ended_within(attachment.config.stop_grace_s, pid, process):
        # The marker stays: the engine still owns its store until it has closed it.
        logger.error(
            "the engine on %s (pid %s) is still closing its store",
            endpoint.address,
            pid,
        )
        return False
    marker.unlink(missing_ok=True)
    _report_exit(attachment, pid)
    return True


def _ended_within(
    grace_s: float, pid: int, process: subprocess.Popen[bytes] | None
) -> bool:
    """Whether the engine ended in time; an own child is reaped, so its status is known."""
    own = process if process is not None and process.pid == pid else None
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if (own.poll() is not None) if own is not None else not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


def _report_exit(attachment: _Attachment, pid: int) -> None:
    """Record a clean close; name the status of an engine that did not close cleanly.

    Only the process that started the engine learns its status. For any other the mark
    of the open store stays, because a clean close was not seen.
    """
    process = attachment.process
    if process is None or process.pid != pid:
        return
    if process.returncode == 0:
        _open_store_mark(attachment.config).unlink(missing_ok=True)
        return
    logger.error(
        "the engine on %s ended with status %s: its store did not close cleanly",
        attachment.endpoint.address,
        process.returncode,
    )


def _stand_down_all(attachments: EngineAttachments) -> None:
    for attachment in list(attachments.attached.values()):
        try:
            stand_down_engine(attachment.endpoint, attachments)
        except EngineRefusal as refusal:
            logger.error("engine stand-down refused: %s", refusal)
        except Exception:
            logger.exception(
                "engine stand-down failed for %s", attachment.endpoint.address
            )


def _service_thread_name(service: str, given: str | None) -> str:
    """The thread name a service asked for, else ``CoService-<service>``."""
    return given or f"CoService-{service}"


class CoServiceSupervisor:
    """Own optional Arbora co-services under the caller's verified context."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._services: dict[str, tuple[threading.Event, threading.Thread]] = {}

    def start_service(
        self,
        name: str,
        run: Callable[[threading.Event], None],
        session: Any,
        *,
        thread_name: str | None = None,
    ) -> None:
        """Start one bounded-restart service in a copy of the ambient context.

        ``thread_name`` names the thread for a service whose thread is part of its
        contract (the terminal-mode HTTP host); the default is ``CoService-<name>``.
        """
        if session is None:
            raise PermissionError("verified co-service session is required")
        context = contextvars.copy_context()
        stop_event = threading.Event()
        thread = threading.Thread(
            target=context.run,
            args=(self._run_supervised, name, run, stop_event),
            name=_service_thread_name(name, thread_name),
            daemon=True,
        )
        with self._lock:
            if name in self._services:
                raise RuntimeError(f"co-service {name!r} is already running")
            self._services[name] = (stop_event, thread)
        try:
            thread.start()
        except BaseException:
            with self._lock:
                self._services.pop(name, None)
            raise
        logger.info("co-service %s started", name)

    def _run_supervised(
        self,
        name: str,
        run: Callable[[threading.Event], None],
        stop_event: threading.Event,
    ) -> None:
        restarts: list[float] = []
        while not stop_event.is_set():
            self._run_once(name, run, stop_event)
            if stop_event.is_set():
                return
            now = time.monotonic()
            restarts = [
                then for then in restarts if now - then < _RESTART_WINDOW_SECONDS
            ]
            restarts.append(now)
            if len(restarts) > _MAX_RESTARTS:
                logger.error("co-service %s exceeded its restart bound", name)
                return
            stop_event.wait(min(2.0 ** len(restarts), _MAX_BACKOFF_SECONDS))

    @staticmethod
    def _run_once(
        name: str,
        run: Callable[[threading.Event], None],
        stop_event: threading.Event,
    ) -> None:
        try:
            run(stop_event)
        except Exception:
            logger.exception("co-service %s crashed", name)
        else:
            if not stop_event.is_set():
                logger.error("co-service %s exited without a stop request", name)

    def service_thread(self, name: str) -> threading.Thread | None:
        """The thread this supervisor started for ``name``, if it still holds it."""
        with self._lock:
            service = self._services.get(name)
        return None if service is None else service[1]

    def stop_all(self, timeout: float = 10.0) -> bool:
        """Signal all services and join within one shared shutdown deadline."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._lock:
            services = list(self._services.items())
        for _name, (stop_event, _thread) in services:
            stop_event.set()
        for name, service in services:
            self._join_service(name, service, max(0.0, deadline - time.monotonic()))
        return not self.running()

    def stop_service(self, name: str, timeout: float = 5.0) -> bool:
        """Stop one caller-owned service without stopping borrowed siblings."""
        with self._lock:
            service = self._services.get(name)
        if service is None:
            return True
        service[0].set()
        return self._join_service(name, service, max(0.0, timeout))

    def _join_service(
        self,
        name: str,
        service: tuple[threading.Event, threading.Thread],
        timeout: float,
    ) -> bool:
        thread = service[1]
        if thread is threading.current_thread():
            return False
        thread.join(timeout=timeout)
        if thread.is_alive():
            logger.error(
                "co-service %s did not stop before the shutdown deadline", name
            )
            return False
        with self._lock:
            # A concurrent stop/start must not lose the replacement's handle.
            if self._services.get(name) is service:
                self._services.pop(name)
        return True

    def running(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(
                name
                for name, (_event, thread) in self._services.items()
                if thread.is_alive()
            )


class NativeGatewayApplication:
    """Concrete application behavior behind the gateway transport port."""

    def __init__(
        self,
        invocation: HostedInvocation | None = None,
        *,
        fleet: FleetState,
        engine_provider: Callable[[], Any],
        caches: HostCaches,
    ) -> None:
        from arbora.api.http.held_write import OpenPlans

        self._open_plans = OpenPlans.by_setting(getattr(invocation, "services", None))
        self._engine_provider = engine_provider
        self._invocation = invocation
        self._fleet = fleet
        self._caches = caches

    async def execute_tool(self, tool: str, /, **kwargs: Any) -> Any:
        return await runtime._execute_tool(self._caches.tools, tool, **kwargs)

    async def invoke_operation(
        self,
        op_id: str,
        params: Mapping[str, Any],
        /,
        *,
        request: Any,
        idempotency_key: str | None = None,
        plan_ref: str | None = None,
    ) -> Any:
        from arbora.api.http.held_write import ask_or_plan, request_name
        from arbora.api.invoke.pipeline import OperationRefused, invoke
        from arbora.api.registry import Surface
        from arbora.security.operation_result import OpError

        hosted = self._invocation
        if hosted is None:
            raise OperationRefused("UNAVAILABLE", {"capability": "invoke"})
        caller = await hosted.authenticator.authenticate(request)
        # The key is not part of the name: a route of the page makes a new one each time.
        result = await ask_or_plan(
            lambda planned: invoke(
                op_id,
                params,
                caller,
                Surface.HTTP,
                services=hosted.services,
                idempotency_key=idempotency_key,
                plan_ref=plan_ref,
                require_plan=planned,
            ),
            self._open_plans,
            lambda: request_name(caller, op_id, params, None),
            False,
            plan_ref,
        )
        if isinstance(result, OpError):
            raise OperationRefused(result.code, result.details)
        if result.code != "OK":
            raise OperationRefused(result.code, result.details)
        return result.value

    def engine(self) -> Any:
        return self._engine_provider()

    def ensure_tools_registered(self) -> None:
        runtime.ensure_tools_registered(self._caches)

    def compose_coding_door(self, app: Any) -> None:
        """Put the door for coding sessions behind the routes of ``app``."""
        if self._invocation is not None:
            self._invocation.serve_acp(app)

    def mount_rest_routes(
        self,
        app: Any,
        *,
        prefix: str,
        services: Any = None,
        visibility: Any = None,
        authenticator: Any = None,
        invoke: Any = None,
    ) -> None:
        """Mount the composed operation API, the one HTTP surface (ARBORA-HOST-R047).

        An application without a composed invocation needs every API dependency;
        nothing else is mounted in their place.
        """
        dependencies = (services, visibility, authenticator, invoke)
        if self._invocation is not None:
            if any(value is not None for value in dependencies):
                raise ValueError("cannot replace composed invocation dependencies")
            self._invocation.mount_http(app, prefix=prefix)
            return
        from arbora.api.registry.eg_binding import EgContractError

        if any(value is None for value in dependencies):
            raise EgContractError(
                "API composition requires services/auth/visibility/invoke"
            )
        from arbora.api.http.app import create_api_application

        child = create_api_application(
            services=services,
            visibility=visibility,
            authenticator=authenticator,
            invoke=invoke,
            config=services.config,
        )
        # Gateway callers already pass their /api prefix; an empty prefix uses
        # the public API root rather than mounting versioned routes at /v1.
        app.mount((prefix.rstrip("/") or "/api") + "/v1", child)

    def remote_oauth_grant_bindings(self, actor: Any) -> Sequence[Any]:
        return self._fleet.oauth_brokers.grant_bindings(actor)


def install_gateway_application(
    invocation: HostedInvocation | None = None,
    *,
    gateway: GatewayState,
    fleet: FleetState,
    engine_provider: Callable[[], Any],
    caches: HostCaches,
) -> NativeGatewayApplication:
    """Install the native application adapter at the process composition root."""

    application = NativeGatewayApplication(
        invocation,
        fleet=fleet,
        engine_provider=engine_provider,
        caches=caches,
    )
    gateway.bind_application(application)
    return application


def start_composed_services(
    session: Any,
    engine: Any,
    *,
    action_policies: ActionPolicies,
    tools: ToolTable,
    browser: BrowserState,
    telemetry: Telemetry,
    host: Any,
    settings: RuntimeConfig,
    messaging_intake_enabled: bool | None = None,
    served_network: bool = False,
    session_boundary: Any = None,
) -> CoServiceSupervisor:
    """Start Arbora messaging intake and the arbora-owned WebUI host."""

    plan = detect_composition(
        engine,
        settings=settings,
        messaging_intake_enabled=messaging_intake_enabled,
        served_network=served_network,
    )
    supervisor = CoServiceSupervisor()
    if plan.messaging_intake_configured:
        start_messaging_intake(supervisor, engine, session, plan.intake_platforms)
    elif plan.messaging_configured:
        logger.info("messaging credentials are present but inbound intake is disabled")

    if _explicitly_true(read_env("MEMORY_WEBHOOKS_ENABLED")):
        start_memory_webhook_pump(supervisor, engine, session)
    parts: dict[str, Any] = {
        "action_policies": action_policies,
        "engine": engine,
        "verbs": tools.verbs,
        "browser": browser,
        "telemetry": telemetry,
        "host_context": host,
    }
    start = _start_web_ui if plan.web_ui_enabled else _start_decisions_page
    start(supervisor, tools, session, parts, session_boundary)
    return supervisor


def _start_web_ui(
    supervisor: CoServiceSupervisor,
    tools: ToolTable,
    session: Any,
    parts: dict[str, Any],
    boundary: Any,
) -> None:
    if boundary is not None:
        parts["session_boundary"] = boundary
    delegation = webui_mcp_delegation_helpers(tools)
    runner = partial(run_web_ui, mcp_delegation=delegation, **parts)
    supervisor.start_service("overstory", runner, session)


def _start_decisions_page(
    supervisor: CoServiceSupervisor,
    tools: ToolTable,
    session: Any,
    parts: dict[str, Any],
    _boundary: Any = None,
) -> None:
    """Without sign-in a person decides on a page, also beside stdio (IDENTITY-R004.6)."""
    from arbora.security import anonymous

    if not anonymous.enabled():
        return
    if not can_serve_page():
        logger.warning("no web interface with a page for decisions is installed")
        return
    page = WebParts(mcp_delegation=webui_mcp_delegation_helpers(tools), **parts)
    runner = partial(run_confirm_page, parts=page)
    supervisor.start_service("decisions-page", runner, session)
