#!/usr/bin/python
from __future__ import annotations

from types import MappingProxyType

from arbora.core.environment import read_env

"""The ONE shared runtime health-check core for arbora (CONCEPT:MERISTEM-OS.observability.no-op-without-metrics).

Both the REST gateway (the REST gateway's ``/health``
and ``/health/ready``, plus ``graph_configure(action="health")``'s REST twin
``POST /api/graph/configure``) and the MCP server
(the MCP server's ``/health``/``/health/ready`` routes and
its ``graph_configure`` tool) dispatch into :func:`collect_health` — async
transports through :func:`collect_health_async` — so there is exactly one
implementation of "is this deployment actually healthy", never two that can
drift (CONCEPT:MERISTEM-OS.config.two-surfaces-by-default).

Replaces the historical stub that returned ``{"status": "ok"}`` unconditionally
and never checked anything — which reported healthy through a ~2.5-minute real
engine outage. The hard rule this module exists to enforce:

    A probe that errors is UNHEALTHY with the reason. NEVER a probe whose
    failure is swallowed into "ok".

Every individual check function may itself misbehave (import error, a driver
bug, a genuinely hung socket) — :func:`collect_health` treats an exception OR a
timeout from a check exactly the same as an explicit ``unhealthy`` result: it
never lets a broken probe read as healthy, and it never lets a probe hang the
endpoint past its bound (each check runs in its own thread with a hard wall-
clock ceiling; a stuck check is abandoned, not awaited).

Four-state semantics per check (CONCEPT:MERISTEM-OS.observability.co-service-visibility):

* ``ok``             — configured (or mandatory) and verified reachable/healthy.
* ``unhealthy``       — configured (or mandatory) and NOT healthy. Always carries
  a ``reason``.
* ``not_configured``  — optional co-service/dependency that is simply not turned
  on in this deployment. Informational only; never fails the overall rollup.
* ``degraded``        — configured and PARTIALLY impaired in a way that is, by
  design, never part of the mandatory contract — e.g. an optional read-only
  kg_connections mirror (neo4j/falkordb/ladybug/...) that failed to construct.
  The medulla engine authority is independent of these by
  construction, so readiness must not pull arbora out of Service routing
  over one; ``degraded`` carries a ``reason``/``detail`` like ``unhealthy``
  does, but — same as ``not_configured`` — never fails the overall rollup.

Liveness vs readiness (CONCEPT:MERISTEM-OS.deployment.liveness-vs-readiness-split — see the callers):
this module computes ONE truthful report; it is the callers (the HTTP routes)
that decide what to do with it. A liveness probe must keep returning 200 (the
process itself is alive and answering) even when the body says "unhealthy" —
killing/restarting a process because a *downstream dependency* is unreachable
just crash-loops a perfectly fine pod. A readiness probe maps the SAME report's
overall status onto the HTTP status code (200/503) so kubelet stops routing
traffic without touching the process.

No secret values ever appear in the payload: connection strings/DSNs/tokens are
never included; only counts, booleans, resolved modes, and platform/check
names. Raw engine endpoint strings are deliberately redacted to counts, matching
the same convention already used by ``deployment/doctor.py``'s ``_check_engine``
(an endpoint string can embed a local path or user-specific topology detail).
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as _FutureTimeoutError
from typing import Any, NotRequired, TypedDict, cast
from urllib.parse import urlsplit

from arbora.observability.start_machine import SERVES
from arbora.observability.state import IDENTITY_CONTRACT_KEY, HealthState
from arbora.security.error_surface import carry_errors

logger = logging.getLogger(__name__)

__all__ = [
    "HealthCheck",
    "HealthReport",
    "collect_health",
    "collect_health_async",
    "is_overall_healthy",
    "claim_readiness_authority",
    "release_readiness_authority",
]

# The outer async route hop has its OWN reserved lane. asyncio.to_thread() uses
# the process-wide default executor, which is shared with model, orchestration,
# backup, and connector work. During a long native backup that pool saturated;
# otherwise-cheap /health calls queued behind it until kubelet killed the healthy
# foreground process. Two workers let liveness and readiness overlap without
# competing with general work. This is a correctness constant, not an operator
# tuning surface (CONCEPT:MERISTEM-OS.deployment.liveness-vs-readiness-split).
_COLLECTOR_EXECUTOR = ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="au-health-collector"
)

# One small shared worker pool for every individual probe — created once, reused across
# every /health hit. Sized generously above the current check count so every
# check always gets its own thread and none queue behind another.
_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="au-health-probe")

# Transport-level connect timeout per probe attempt (engine/kafka/stardog).
_PROBE_TIMEOUT_S = 0.75
# Hard wall-clock ceiling per check, enforced from OUTSIDE the check function
# itself — this is what makes "/health must never hang" true even if a check's
# own internal bound is buggy or missing.
_CHECK_WALL_TIMEOUT_S = 2.0

# Per-check overrides for the wall-clock ceiling above. Every other check here
# is a bounded TCP connect (``_PROBE_TIMEOUT_S`` = 0.75s), so the 2.0s default
# is already generous for them -- tightening it per-check would only weaken
# the "a hung probe is bounded" guarantee for no benefit.
#
# ``fleet_supervision`` is different: it is a real graph read, cached (see
# ``_FleetSupervisionCache`` below) so it very rarely runs synchronously on
# the hot path any more -- but when it DOES (process cold start, or the cache
# has gone past ``_FLEET_SUPERVISION_MAX_STALENESS_S``), the observed real
# cost of that scan on the live pod ranged 800ms-1.7s and peaked at 3.4s.
# 2.0s made that peak a FALSE "unhealthy" -- the system was busy serving, not
# down -- which is worse than no check at all: a probe that fails under
# exactly the load it exists to report on gets a healthy pod pulled from
# Service. 5.0s covers the observed peak with headroom while still bounding
# a truly wedged check to a single-digit-second delay, not forever.
_CHECK_TIMEOUT_OVERRIDES: Mapping[str, float] = MappingProxyType(
    {
        "fleet_supervision": 5.0,
    }
)

# The wall a route gives one collection: the slowest probe's bound (5.0 s,
# ``fleet_supervision``) plus scheduling headroom. "/health must never hang"
# has to hold at the route too, even when the scheduler starves the
# collector: past this wall a collection reports itself truthfully instead
# of holding the route (ARBORA-HOST-R008.1007.1). If a probe bound ever
# rises toward this wall, raise the wall with it.
COLLECTION_WALL_TIMEOUT_S = 8.0


class HealthCheck(TypedDict, total=False):
    """One non-secret, bounded runtime dependency check."""

    name: str
    status: str
    latency_ms: float
    reason: str
    detail: dict[str, Any]


class HealthReport(TypedDict):
    """Stable contract shared by every liveness/readiness transport."""

    status: str
    checks: list[HealthCheck]
    generated_at: str
    components: NotRequired[dict[str, Any]]


# --------------------------------------------------------------------------- #
# result builders
# --------------------------------------------------------------------------- #
def _ok(name: str, *, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "status": "ok"}
    if detail:
        out["detail"] = detail
    return out


def _unhealthy(
    name: str, reason: str, *, detail: dict[str, Any] | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "status": "unhealthy", "reason": reason}
    if detail:
        out["detail"] = detail
    return out


def _raised(what: str, exc: BaseException) -> str:
    """The reason of a check that raised: the kind of error only.

    Every signed-in person may read the report, and the text of an engine refusal names
    graphs and people. The log keeps the error under its own rule for secrets.
    """
    return f"{what} raised {type(exc).__name__}"


def _not_configured(name: str, reason: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "status": "not_configured"}
    if reason:
        out["reason"] = reason
    return out


def _degraded(
    name: str, reason: str, *, detail: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Configured-but-partially-impaired, where the impairment is, by design,
    outside the mandatory contract (see the module docstring's four-state
    semantics). Never counted as ``unhealthy`` by :func:`collect_health`'s
    rollup — informational only, same as ``not_configured``."""
    out: dict[str, Any] = {"name": name, "status": "degraded", "reason": reason}
    if detail:
        out["detail"] = detail
    return out


def _tcp_reachable(host: str, port: int, timeout: float) -> bool:
    """Bounded raw TCP connect — proves a listener exists, nothing more."""
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# individual checks — each is synchronous and returns a result dict; each is
# run inside the bounded wrapper below, so an uncaught exception or a hang is
# converted to "unhealthy", never swallowed into "ok".
# --------------------------------------------------------------------------- #
HealthProbe = Callable[[Any], dict[str, Any]]


def _bound_probe(health: HealthState, name: str, *, mandatory: bool) -> dict[str, Any]:
    probe = health.probes.get(name)
    if probe is None:
        if mandatory:
            return _unhealthy(name, "the host has not bound this probe")
        return _not_configured(name, "the host has not bound this probe")
    result = dict(probe(health.authority.session))
    result.setdefault("name", name)
    return result


def _check_engine(cfg: Any) -> dict[str, Any]:
    """Reachability of the knowledge engine; the engine is never "not configured"."""
    return _bound_probe(cfg.health, "engine", mandatory=True)


def _check_kg_host_daemon(cfg: Any) -> dict[str, Any]:
    """Optional dependency probe bound by the host."""
    return _bound_probe(cfg.health, "kg_host_daemon", mandatory=False)


def _check_tool_task_consumer(cfg: Any) -> dict[str, Any]:
    """The A2A tool-task consumer the host starts (ARBORA-A2A-R002.2.3.2).

    Not configured for a host that serves no A2A; ``UNAVAILABLE`` for a host that
    serves A2A without the engine client or before its consumer polls.
    """
    return _bound_probe(cfg.health, "tool_task_consumer", mandatory=False)


def _check_outbox_consumers(cfg: Any) -> dict[str, Any]:
    """The outbox consumers the host schedules; an unserved topic is informational."""
    return _bound_probe(cfg.health, "outbox_consumers", mandatory=False)


def _check_approval_seed(cfg: Any) -> dict[str, Any]:
    """The default approval rules the host seeds at start (ARBORA-OPS-R918.8.2)."""
    return _bound_probe(cfg.health, "approval_seed", mandatory=False)


def _check_action_rules(cfg: Any) -> dict[str, Any]:
    """The stored action rules; a damaged one is named by its id (ARBORA-OPS-R918.34)."""
    return _bound_probe(cfg.health, "action_rules", mandatory=False)


def _check_messaging(cfg: Any) -> dict[str, Any]:
    """Messaging co-service (Telegram/Slack/Mattermost/...) — configured iff any
    platform has credentials in the environment; healthy iff every configured
    platform has a connected backend instance IN THIS PROCESS.

    This intentionally reflects only this process's view, matching the
    self-composing entrypoint (arbora starting messaging in-process when
    configured): each process's own health is authoritative for itself. Never
    instantiates a backend or performs network I/O — read-only registry scan.
    """
    from arbora.messaging.registry import MessagingRegistry

    registry = MessagingRegistry.instance()
    configured = registry.configured_backend_ids()
    if not configured:
        return _not_configured(
            "messaging", "no messaging platform credentials configured"
        )
    down = [
        backend_id
        for backend_id in configured
        if not bool(getattr(registry.get_backend(backend_id), "is_connected", False))
    ]
    detail = {"configured": configured, "down": down}
    if down:
        return _unhealthy(
            "messaging",
            f"{len(down)}/{len(configured)} configured platform(s) not connected "
            f"in this process: {', '.join(down)}",
            detail=detail,
        )
    return _ok("messaging", detail=detail)


def parse_connector_components(body: Mapping[str, Any]) -> list[Any]:
    """Validate each ``components`` entry as a ``ComponentHealthState``.

    A malformed entry raises; it is never read as healthy.
    """
    from scion_sdk.host import ComponentHealthState

    entries = body.get("components") or ()
    # A child's body is decoded JSON: its enum and timestamp arrive as strings.
    return [
        ComponentHealthState.model_validate(entry, strict=False) for entry in entries
    ]


def connector_components_probe(
    read_bodies: Callable[[Any], Mapping[str, Mapping[str, Any]]],
) -> HealthProbe:
    """Build the probe that reads connector component states (ARBORA-MESSAGING-R005.1.1).

    ``read_bodies(session)`` returns each connector's health body by connector
    id. The probe alerts only where ``should_alert`` holds: an enabled,
    initialized component that is degraded or unavailable. An unconfigured
    connector is reported ``not_configured`` and raises no alert.
    """
    from scion_sdk.host import should_alert

    def probe(session: Any) -> dict[str, Any]:
        alerts: list[dict[str, str]] = []
        states: dict[str, str] = {}
        for connector, body in sorted(read_bodies(session).items()):
            for component in parse_connector_components(body):
                states[f"{connector}/{component.component_id}"] = (
                    component.lifecycle_state.value
                )
                if should_alert(component):
                    alerts.append(
                        {
                            "connector": connector,
                            "component": component.component_id,
                            "state": component.lifecycle_state.value,
                            "reason": component.availability_reason or "",
                        }
                    )
        detail = {"components": states, "alerts": alerts}
        if alerts:
            return _degraded(
                "connector_components",
                f"{len(alerts)} connector component(s) need attention",
                detail=detail,
            )
        if states and all(v == "Unconfigured" for v in states.values()):
            return {**_not_configured("connector_components"), "detail": detail}
        return _ok("connector_components", detail=detail)

    return probe


def _check_connector_components(cfg: Any) -> dict[str, Any]:
    """Connector component states, bound by the host."""
    return _bound_probe(cfg.health, "connector_components", mandatory=False)


def _check_state_store(cfg: Any) -> dict[str, Any]:
    """Optional dependency probe bound by the host."""
    return _bound_probe(cfg.health, "state_store", mandatory=False)


def claim_readiness_authority(health: HealthState, session: Any) -> object:
    """Claim the process readiness authority for one serving owner.

    A token is returned instead of exposing ownership as a caller-controlled
    boolean.  Only the owner holding that opaque token may release the session;
    a second arbora composition fails closed rather than clobbering the
    authority used by an already-serving process.
    """

    owner = health.authority.claim(session)
    _FLEET_SUPERVISION_CACHE.invalidate()
    return owner


def release_readiness_authority(health: HealthState, owner: object) -> bool:
    """Release readiness only when ``owner`` is the active opaque token."""

    if not health.authority.release(owner):
        return False
    _FLEET_SUPERVISION_CACHE.invalidate()
    return True


# --------------------------------------------------------------------------- #
# fleet_supervision: cached, bounded-staleness readiness verdict
#
# Traced on the live pod: readinessProbe (periodSeconds=10) -> this check ->
# collect_fleet_health() -> full-scan Cypher reads (unindexable tenant-scope
# disjunction on the goal registry, plus session/domain aggregates and the
# worker registry) averaging 800ms-1.7s and peaking at 3.4s. That made this
# ONE check 45% of all slow-query log lines on the pod, forever, every 10s --
# self-inflicted baseline load competing with every other request for the
# same engine.
#
# A readiness probe answers "can this pod serve traffic right now" -- it does
# not need a graph scan re-run on every single kubelet tick to answer that.
# The cheapest query is the one you don't run, so this check now serves a
# recently-computed verdict from an in-process cache with a TTL well above the
# probe cadence, and refreshes it in the BACKGROUND (never blocking a probe
# response on the scan) once the cache goes stale. Staleness is bounded and
# visible: every response carries ``detail._cache`` (age/ttl/stale), and a
# verdict is never served past ``_FLEET_SUPERVISION_MAX_STALENESS_S`` without
# forcing a synchronous recompute -- a genuinely-down subsystem still surfaces
# as unhealthy, just on a bounded delay instead of on every single tick.
# --------------------------------------------------------------------------- #

# > 2x the observed readinessProbe periodSeconds (10s): background refreshes
# fire roughly every 3rd probe tick instead of every tick, cutting the actual
# query rate ~3x while keeping detected-outage latency well inside what a k8s
# readiness gate already tolerates.
_FLEET_SUPERVISION_CACHE_TTL_S = 30.0
# Hard ceiling on how old a served verdict may ever be. If the background
# refresh thread dies, wedges, or is starved, a probe hitting this bound forces
# an inline synchronous recompute rather than serve indefinitely-stale data --
# this is what keeps the check honest, not just cheap.
_FLEET_SUPERVISION_MAX_STALENESS_S = 120.0


def _collect_fleet_supervision_check(cfg: Any) -> dict[str, Any]:
    """Fleet supervisory evidence through the host-bound probe (mandatory)."""
    return _bound_probe(cfg.health, "fleet_supervision", mandatory=True)


class _FleetSupervisionCache:
    """Stale-while-revalidate cache for one expensive, bounded readiness check.

    - Cold (no entry yet), or older than ``max_staleness_s``: compute inline
      and block the caller -- this is the ONLY path that can still take as
      long as the underlying scan does.
    - Fresh (age < ``ttl_s``): return the cached verdict immediately.
    - Stale but under ``max_staleness_s``: return the cached verdict
      immediately AND kick off exactly one background refresh (a second probe
      arriving mid-refresh sees ``refreshing`` already set and just reuses the
      stale entry -- no thundering herd against the engine).
    """

    def __init__(self, ttl_s: float, max_staleness_s: float) -> None:
        self._ttl_s = ttl_s
        self._max_staleness_s = max_staleness_s
        self._lock = threading.Lock()
        # Serializes every actual call into ``compute`` (inline AND
        # background) so two callers racing a cold cache (e.g. the REST and
        # MCP readiness routes both hit within the same process at pod
        # startup) can never dogpile the engine with duplicate concurrent
        # scans -- the second waiter re-checks freshness once it acquires
        # this lock instead of unconditionally recomputing.
        self._compute_lock = threading.Lock()
        self._result: dict[str, Any] | None = None
        self._computed_at: float | None = None
        self._refreshing = False

    def invalidate(self) -> None:
        with self._lock:
            self._result = None
            self._computed_at = None

    def _store(self, result: dict[str, Any]) -> None:
        with self._lock:
            self._result = result
            self._computed_at = time.monotonic()
            self._refreshing = False

    def _refresh_in_background(self, compute: Callable[[], dict[str, Any]]) -> None:
        def _run() -> None:
            with self._compute_lock:
                try:
                    result = compute()
                except Exception as exc:
                    logging.getLogger(__name__).debug(
                        "never let a wedged refresh crash silently or hide behind stale 'ok' forever",
                        exc_info=True,
                    )
                    result = _unhealthy(
                        "fleet_supervision",
                        _raised("background refresh", exc),
                    )
            self._store(result)

        threading.Thread(
            target=carry_errors(_run), name="au-fleet-supervision-refresh", daemon=True
        ).start()

    def _get(self, compute: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            result = self._result
            computed_at = self._computed_at
            already_refreshing = self._refreshing
            age = None if computed_at is None else now - computed_at
            force_inline = result is None or (
                age is not None and age >= self._max_staleness_s
            )
            should_start_refresh = (
                not force_inline
                and age is not None
                and age >= self._ttl_s
                and not already_refreshing
            )
            if should_start_refresh:
                self._refreshing = True

        if force_inline:
            # Cold start, or so stale it is no longer a truthful readiness
            # signal -- compute synchronously so a real, ongoing outage can
            # never be masked by a wedged/absent background refresh. Guard
            # with the compute lock and re-check freshness once acquired: a
            # concurrent caller may have already refreshed the entry while
            # this one was waiting, in which case reuse that instead of
            # scanning a second time back-to-back.
            with self._compute_lock:
                recheck_now = time.monotonic()
                with self._lock:
                    result = self._result
                    computed_at = self._computed_at
                    recheck_age = (
                        None if computed_at is None else recheck_now - computed_at
                    )
                    still_needs_compute = result is None or (
                        recheck_age is not None and recheck_age >= self._max_staleness_s
                    )
                if still_needs_compute:
                    result = compute()
                    self._store(result)
                    age = 0.0
                else:
                    age = recheck_age
        elif should_start_refresh:
            self._refresh_in_background(compute)

        # Invariant: by this point `result` is never None -- either the
        # `force_inline` branch above just computed and stored one, or it
        # wasn't taken, which per `force_inline`'s own condition means the
        # `self._result` read at the top of this call was already non-None.
        assert result is not None, "fleet_supervision cache produced no result"
        annotated = dict(result)
        detail = dict(annotated.get("detail") or {})
        detail["_cache"] = {
            "age_s": round(age, 3) if age is not None else 0.0,
            "ttl_s": self._ttl_s,
            "max_staleness_s": self._max_staleness_s,
            "stale": bool(age is not None and age >= self._ttl_s),
        }
        annotated["detail"] = detail
        return annotated


_FLEET_SUPERVISION_CACHE = _FleetSupervisionCache(
    _FLEET_SUPERVISION_CACHE_TTL_S, _FLEET_SUPERVISION_MAX_STALENESS_S
)


def _check_fleet_supervision(cfg: Any) -> dict[str, Any]:
    """Truthful fleet-supervision readiness, served from the bounded cache above.

    See :func:`_collect_fleet_supervision_check` for what is actually read and
    why a bound session is required, and the ``_FleetSupervisionCache``
    docstring for the staleness contract. This is on the readinessProbe hot
    path (kubelet, every ``periodSeconds``), so it must never be the thing
    that makes the probe itself expensive -- a genuinely down dependency still
    surfaces as ``unhealthy`` here, just discovered on a bounded cadence
    instead of re-scanned on every tick.
    """

    return _FLEET_SUPERVISION_CACHE._get(lambda: _collect_fleet_supervision_check(cfg))


def _check_kafka_bus(cfg: Any) -> dict[str, Any]:
    """Kafka bus/queue backend — only checked when either
    ``AGENT_BUS_LOG_BACKEND`` or ``TASK_QUEUE_BACKEND`` selects kafka. A bounded
    raw TCP connect to the first configured bootstrap broker.
    """
    bus_backend = str(getattr(cfg, "agent_bus_log_backend", "") or "").strip().lower()
    queue_backend = str(getattr(cfg, "task_queue_backend", "") or "").strip().lower()
    if bus_backend != "kafka" and queue_backend != "kafka":
        return _not_configured(
            "kafka_bus",
            "AGENT_BUS_LOG_BACKEND/TASK_QUEUE_BACKEND is not kafka",
        )
    servers = str(getattr(cfg, "kafka_bootstrap_servers", "") or "").strip()
    if not servers:
        return _unhealthy(
            "kafka_bus",
            "kafka backend selected but KAFKA_BOOTSTRAP_SERVERS is empty",
        )
    server_list = [s.strip() for s in servers.split(",") if s.strip()]
    first = server_list[0] if server_list else ""
    host, _sep, port_s = first.rpartition(":")
    if not host or not port_s.isdigit():
        return _unhealthy(
            "kafka_bus", "KAFKA_BOOTSTRAP_SERVERS is not a valid host:port list"
        )
    detail = {"configured_broker_count": len(server_list)}
    if _tcp_reachable(host, int(port_s), _PROBE_TIMEOUT_S):
        return _ok("kafka_bus", detail=detail)
    return _unhealthy("kafka_bus", "kafka bootstrap broker unreachable", detail=detail)


def _check_stardog_mirror(cfg: Any) -> dict[str, Any]:
    """Continuous Stardog mirror — only checked when ``CONTINUOUS_STARDOG_MIRROR``
    is on. A bounded raw TCP connect to the configured Stardog endpoint (no
    authenticated call — credentials are never exercised by a health probe).
    """
    if not bool(getattr(cfg, "continuous_stardog_mirror", False)):
        return _not_configured("stardog_mirror", "CONTINUOUS_STARDOG_MIRROR is off")

    endpoint = str(read_env("STARDOG_ENDPOINT") or "")
    parts = urlsplit(endpoint if "://" in endpoint else f"//{endpoint}")
    host = parts.hostname
    port = parts.port or 5820
    if not host:
        return _unhealthy("stardog_mirror", "STARDOG_ENDPOINT is not a valid URL")
    if _tcp_reachable(host, port, _PROBE_TIMEOUT_S):
        return _ok("stardog_mirror")
    return _unhealthy("stardog_mirror", "stardog mirror endpoint unreachable")


def _check_kg_mirrors(cfg: Any) -> dict[str, Any]:
    """Optional dependency probe bound by the host."""
    return _bound_probe(cfg.health, "kg_mirrors", mandatory=False)


def _check_embedding_endpoint(cfg: Any) -> dict[str, Any]:
    """Optional dependency probe bound by the host."""
    return _bound_probe(cfg.health, "embedding_endpoint", mandatory=False)


def _check_ranking(cfg: Any) -> dict[str, Any]:
    """Which order ``find`` serves: the engine's, or the floor and why."""
    return _bound_probe(cfg.health, "ranking", mandatory=False)


def _check_code_step(cfg: Any) -> dict[str, Any]:
    """Whether ``execution.run`` can run here (ARBORA-PTE-R008)."""
    return _bound_probe(cfg.health, "code_step", mandatory=False)


def _check_startup_publications(cfg: Any) -> dict[str, Any]:
    """What arbora still publishes of its own, with the count (ARBORA-HOST-R051)."""
    return _bound_probe(cfg.health, "startup_publications", mandatory=False)


def _check_shipped_agents(cfg: Any) -> dict[str, Any]:
    """The shipped agents that can not run, with the reason (ARBORA-BUILTIN-R003)."""
    return _bound_probe(cfg.health, "shipped_agents", mandatory=False)


def _check_start(cfg: Any) -> dict[str, Any]:
    """Where the start of arbora is, and what it serves there (ARBORA-HOST-R051.1)."""
    return _bound_probe(cfg.health, "arbora_start", mandatory=False)


def _check_installed_content(cfg: Any) -> dict[str, Any]:
    """Whether the content of the installed packages is there (ARBORA-HOST-R051.2)."""
    return _bound_probe(cfg.health, "installed_content", mandatory=False)


def _check_compute_capacity(cfg: Any) -> dict[str, Any]:
    """The processor cores arbora may use now (ARBORA-HOST-R052.1)."""
    return _bound_probe(cfg.health, "compute_capacity", mandatory=False)


def start_field(report: Mapping[str, Any]) -> dict[str, Any]:
    """What ``/health/ready`` says about the start: the name of its state."""
    for check in report.get("checks") or ():
        if isinstance(check, Mapping) and check.get("name") == "arbora_start":
            detail = check.get("detail")
            state = detail.get("state") if isinstance(detail, Mapping) else None
            # The route is open to everybody: only a name of the closed set gets out.
            return {"start": state} if state in SERVES else {}
    return {}


def content_field(report: Mapping[str, Any]) -> dict[str, Any]:
    """What ``/health/ready`` says while arbora's own content is not there (R051.2).

    Prompts, resources and skills are refused then, so "ready" alone would say too much.
    """
    for check in report.get("checks") or ():
        if isinstance(check, Mapping) and check.get("name") == "installed_content":
            detail = check.get("detail")
            state = detail.get("state") if isinstance(detail, Mapping) else None
            return {"content": state} if state in _CONTENT_NOT_THERE else {}
    return {}


#: Loaded content is there: the first request hands it over.
_CONTENT_NOT_THERE = frozenset({"waiting", "loading", "failed"})


def pending_publications(report: Mapping[str, Any]) -> int:
    """How many components of its own the host has still to publish."""
    for check in report.get("checks") or ():
        if isinstance(check, Mapping) and check.get("name") == "startup_publications":
            detail = check.get("detail")
            pending = detail.get("pending") if isinstance(detail, Mapping) else 0
            return pending if isinstance(pending, int) else 0
    return 0


def publications_field(report: Mapping[str, Any]) -> dict[str, Any]:
    """What ``/health/ready`` says about them: a count while one is open, else nothing."""
    pending = pending_publications(report)
    if not pending:
        return {}
    return {"publications": {"status": "pending", "pending": pending}}


def run_bound_probe(health: HealthState, name: str) -> dict[str, Any] | None:
    """One host-bound probe's result, or ``None`` when the host bound none."""
    if health.probes.get(name) is None:
        return None
    return _bound_probe(health, name, mandatory=False)


def _check_source_provenance(cfg: Any) -> dict[str, Any]:
    """Source-layout / immutable-image provenance (R-24/U-26/BUG-172).

    The host binds the probe (``deployment.live_mount_guard.source_provenance_probe``); a
    host that binds none reports ``not_configured``, informational and never failing.
    """
    return _bound_probe(cfg.health, "source_provenance", mandatory=False)


# Ordered so the mandatory check reports first; order is otherwise cosmetic.
_CHECKS: tuple[tuple[str, Callable[[Any], dict[str, Any]]], ...] = (
    ("engine", _check_engine),
    ("source_provenance", _check_source_provenance),
    ("kg_host_daemon", _check_kg_host_daemon),
    ("tool_task_consumer", _check_tool_task_consumer),
    ("messaging", _check_messaging),
    ("outbox_consumers", _check_outbox_consumers),
    ("approval_seed", _check_approval_seed),
    ("action_rules", _check_action_rules),
    ("state_store", _check_state_store),
    ("connector_components", _check_connector_components),
    ("fleet_supervision", _check_fleet_supervision),
    ("kafka_bus", _check_kafka_bus),
    ("stardog_mirror", _check_stardog_mirror),
    ("kg_mirrors", _check_kg_mirrors),
    ("embedding_endpoint", _check_embedding_endpoint),
    ("ranking", _check_ranking),
    ("arbora_start", _check_start),
    ("installed_content", _check_installed_content),
    ("compute_capacity", _check_compute_capacity),
    ("startup_publications", _check_startup_publications),
    ("shipped_agents", _check_shipped_agents),
    ("code_step", _check_code_step),
)


def _submit_check(
    fn: Callable[[], dict[str, Any]], timeout: float | None
) -> tuple[Future, float, float]:
    """Submit one check to the shared pool; return its future, bound and start."""
    bound = _CHECK_WALL_TIMEOUT_S if timeout is None else timeout
    started = time.monotonic()
    future: Future = _EXECUTOR.submit(carry_errors(fn))
    return future, bound, started


def _finish_check(
    future: Future, name: str, bound: float, started: float, deadline: float
) -> dict[str, Any]:
    """Collect one submitted check; NEVER let it read as healthy on failure.

    The wait is capped by the check's own bound AND by the collection's
    shared ``deadline``: a check unfinished at the deadline has by
    definition run past its own bound, so it reports unhealthy with that
    reason. A collection that waits each bound in turn serialises the pool
    and turns its wall-clock cost into the sum of the bounds instead of
    the slowest single check (ARBORA-HOST-R008.1007.1).
    """
    wait = min(bound, max(deadline - time.monotonic(), 0.0))
    try:
        result = future.result(timeout=wait)
    except _FutureTimeoutError:
        result = _unhealthy(name, f"probe exceeded its {bound:.1f}s bound")
    except Exception as exc:
        # The one place a bug INSIDE a check function still cannot report
        # healthy — any exception here becomes an explicit "unhealthy", never
        # a swallowed pass. (CONCEPT:MERISTEM-OS.observability.no-op-without-metrics)
        logger.warning("health probe %s raised", name, exc_info=exc)
        result = _unhealthy(name, _raised("probe", exc))
    result.setdefault("name", name)
    result["latency_ms"] = round((time.monotonic() - started) * 1000.0, 1)
    return result


def _run_bounded(
    name: str, fn: Callable[[], dict[str, Any]], *, timeout: float | None = None
) -> dict[str, Any]:
    """Run one check on the shared pool; NEVER let it read as healthy on
    failure or hang the caller past its wall-clock bound.

    ``timeout`` defaults to ``_CHECK_WALL_TIMEOUT_S``; pass an override (see
    ``_CHECK_TIMEOUT_OVERRIDES``) for a check whose truthful worst case is
    documented to exceed the generic default.
    """
    future, bound, started = _submit_check(fn, timeout)
    return _finish_check(future, name, bound, started, started + bound)


def _health_config(health: HealthState) -> Any:
    """The settings the in-process checks read."""
    from types import SimpleNamespace

    return SimpleNamespace(
        health=health,
        agent_bus_log_backend=read_env("AGENT_BUS_LOG_BACKEND"),
        task_queue_backend=read_env("TASK_QUEUE_BACKEND"),
        kafka_bootstrap_servers=read_env("KAFKA_BOOTSTRAP_SERVERS"),
        continuous_stardog_mirror=read_env("CONTINUOUS_STARDOG_MIRROR"),
    )


def _collect_checks(cfg: Any) -> list[dict[str, Any]]:
    """Submit every check before waiting on any result, under one shared
    deadline.

    Every check is submitted to the bounded pool BEFORE any result is
    waited on, and one collection shares the deadline of the slowest
    probe's bound: the pool runs the checks concurrently, so the
    wall-clock cost of one collection is the slowest single check, never
    their sum (ARBORA-HOST-R008.1007.1).
    """

    def _bind(fn: Callable[[Any], dict[str, Any]]) -> Callable[[], dict[str, Any]]:
        return lambda: fn(cfg)

    submitted = [
        (name, _submit_check(_bind(fn), _CHECK_TIMEOUT_OVERRIDES.get(name)))
        for name, fn in _CHECKS
    ]
    deadline = time.monotonic() + max(bound for _, (_, bound, _) in submitted)
    return [
        _finish_check(future, name, bound, started, deadline)
        for name, (future, bound, started) in submitted
    ]


def collect_health(health: HealthState) -> HealthReport:
    """Run every runtime-health check concurrently and return one truthful report.

    Returns::

        {
          "status": "healthy" | "unhealthy",
          "checks": [
            {"name": str, "status": "ok"|"unhealthy"|"not_configured"|"degraded",
             "latency_ms": float,
             "reason": str (on unhealthy/not_configured/degraded),
             "detail": {...} (optional, non-secret)},
            ...
          ],
          "generated_at": "<iso8601 UTC>",
        }

    Only ``unhealthy`` checks flip the overall rollup — ``degraded`` and
    ``not_configured`` are both informational-only (four-state semantics, see
    the module docstring).

    Never raises. Never blocks past ``_CHECK_WALL_TIMEOUT_S`` per check (all
    checks run in parallel, so the wall-clock cost of this whole function is
    bounded by the SLOWEST single check, not their sum).
    """
    try:
        cfg = _health_config(health)
    except Exception as exc:
        # Config itself is unreadable — that is unambiguously unhealthy, not a
        # reason to fall back to "ok".
        logger.warning("health config unreadable", exc_info=exc)
        return HealthReport(
            status="unhealthy",
            checks=[
                cast(
                    HealthCheck,
                    _unhealthy("config", _raised("AgentConfig()", exc)),
                )
            ],
            generated_at=_now_iso(),
        )

    checks = _collect_checks(cfg)
    overall = (
        "unhealthy" if any(c["status"] == "unhealthy" for c in checks) else "healthy"
    )
    from arbora.messaging.health import messaging_intake_component

    return HealthReport(
        status=overall,
        checks=cast(list[HealthCheck], checks),
        generated_at=_now_iso(),
        components={"messaging_intake": messaging_intake_component()},
    )


async def collect_health_async(health: HealthState) -> HealthReport:
    """Collect health without competing for asyncio's shared default executor.

    HTTP liveness/readiness callers must use this helper instead of
    :func:`asyncio.to_thread`. The reserved collector pool keeps the control
    lane runnable while unrelated blocking work saturates the default pool;
    :func:`collect_health` retains the one truthful implementation and its
    bounded per-check probe pool. The wait itself is bounded by
    ``COLLECTION_WALL_TIMEOUT_S``: a collection unfinished at that wall
    reports itself unhealthy with a named reason instead of holding the
    route (ARBORA-HOST-R008.1007.1).
    """
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(
        _COLLECTOR_EXECUTOR, carry_errors(collect_health), health
    )
    return await _within_collection_wall(future)


async def _within_collection_wall(
    future: asyncio.Future[HealthReport],
) -> HealthReport:
    """One collection's wait, bounded by the route's wall.

    Past the wall the collection cannot prove readiness: it reports that
    truthfully instead of holding the route. The executor call is bounded
    by the collection's own deadline and drains on its own; this wait never
    blocks past the wall (ARBORA-HOST-R008.1007.1).
    """
    try:
        return await asyncio.wait_for(future, timeout=COLLECTION_WALL_TIMEOUT_S)
    except TimeoutError:
        return _wall_bound_report()


def _wall_bound_report() -> HealthReport:
    """The truthful report of a collection that ran past the route's wall."""
    return cast(
        HealthReport,
        {
            "status": "unhealthy",
            "checks": [
                _unhealthy(
                    "collection",
                    "collection exceeded its "
                    f"{COLLECTION_WALL_TIMEOUT_S:.1f}s wall bound",
                )
            ],
            "generated_at": _now_iso(),
        },
    )


def is_overall_healthy(report: Mapping[str, Any]) -> bool:
    """True iff a :func:`collect_health` report's rollup is healthy."""
    # Readiness answers ONE question: can this process safely serve requests and
    # make fleet control decisions right now. The engine and the fleet
    # supervisory evidence contract are mandatory; optional co-services which
    # run in their own deployments stay fully reported but do not decide
    # rotation. Gating routing on those optional services would turn one
    # component's failure into a total one.
    return not failing_checks(report)


def _now_iso() -> str:
    import datetime as _dt

    return _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")


def not_served_authorities(report: Mapping[str, Any]) -> list[str]:
    """Names of fleet supervisory authorities this release does not serve.

    Read from the ``fleet_supervision`` check's ``fleet.health.v1`` evidence;
    a ``not_served`` authority is not applicable and never gates readiness.
    """

    for check in report.get("checks") or ():
        if isinstance(check, Mapping) and check.get("name") == "fleet_supervision":
            deps = (check.get("detail") or {}).get("dependencies") or {}
            return sorted(
                name
                for name, dep in deps.items()
                if isinstance(dep, Mapping) and dep.get("status") == "not_served"
            )
    return []


#: The checks that decide readiness; the rest are reported, never gating.
#: ``collection`` is the wall-bound overshoot of the collection itself
#: (ARBORA-HOST-R008.1007.1): a collection unfinished at the wall has not
#: proven readiness, so it gates readiness fail-closed. No other report
#: ever carries a ``collection`` check.
READINESS_ESSENTIAL = frozenset(
    {"engine", "fleet_supervision", "collection", "approval_seed"}
)

#: Closed vocabulary of process-authority renewal failures. Only these codes
#: reach the unauthenticated readiness route, so it never echoes free text.
PROCESS_AUTHORITY_FAILURE_CODES = frozenset(
    {
        "acquisition_failed",
        "groups_changed",
        "identity_changed",
        "not_renewable",
        "renewal_failed",
        "roles_revoked",
        "too_short_lived",
    }
)


def readiness_reason(health: HealthState) -> str | None:
    """``process_authority_<code>`` while the process lease is not usable for renewal.

    Derived from the registered lease's state: ``Live``, ``RenewDue`` and
    ``Renewing`` report no reason; ``Degraded``, ``Expired`` and ``Revoked``
    report a code from :data:`PROCESS_AUTHORITY_FAILURE_CODES`.
    """
    from arbora.security.actor_context import LeaseState

    lease = health.lease.get()
    if lease is None:
        return None
    state = lease.state
    if state is LeaseState.REVOKED:
        code = lease.revocation_reason
    elif state in (LeaseState.DEGRADED, LeaseState.EXPIRED):
        code = lease.failure_code
    else:
        return None
    if code not in PROCESS_AUTHORITY_FAILURE_CODES:
        code = "renewal_failed"
    return f"process_authority_{code}"


def identity_readiness(health: HealthState) -> dict[str, Any]:
    """``identity`` readiness from the contract state (R030.4.3, R030.4.8).

    ``ready``, ``checking``, ``degraded`` (with ``reason: identity_<code>``) and
    ``stopped`` follow the reconciler. ``unconfigured`` means that
    ``ARBORA_IDENTITY_CLIENT_CONTRACT`` is absent. A set but invalid value is
    ``degraded`` with ``reason: identity_config_invalid``. Codes only, never a
    name or a secret. Reported, never gating: issued tokens stay valid and
    dynamic client registration stays available while the contract is degraded.
    """
    reconciler = health.identity.reconciler.get()
    if reconciler is not None:
        return dict(reconciler.readiness())
    if health.identity.config_invalid:
        return {"status": "degraded", "reason": "identity_config_invalid"}
    return {
        "status": "checking" if read_env(IDENTITY_CONTRACT_KEY, "") else "unconfigured"
    }


#: The route is open to everybody: only a name of the closed set gets out.
_SEED_STATES = frozenset({"not_attempted", "seeding", "seeded", "retry"})


def approval_seed_state(report: Mapping[str, Any]) -> str | None:
    """The name of the state in the ``approval_seed`` check, else ``None``."""
    for check in report.get("checks") or ():
        if isinstance(check, Mapping) and check.get("name") == "approval_seed":
            detail = check.get("detail")
            state = detail.get("approval_seed") if isinstance(detail, Mapping) else None
            return state if state in _SEED_STATES else None
    return None


def failing_checks(report: Mapping[str, Any]) -> list[str]:
    """Names of the essential checks holding readiness down (``unhealthy``)."""

    return sorted(
        str(check.get("name"))
        for check in report.get("checks") or ()
        if isinstance(check, Mapping)
        and check.get("status") == "unhealthy"
        and check.get("name") in READINESS_ESSENTIAL
    )
