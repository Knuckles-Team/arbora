"""The onboarding service, the handshake onboarder and the served catalog digest (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import threading
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from arbora.access.action_policy import ActionPolicies
from arbora.core.environment import read_env
from arbora.fleet.declarations import (
    RESOURCES_URI,
    Declarations,
)
from arbora.fleet.onboarding import (
    FleetOnboarding,
    OnboardingReport,
    OnboardingTrigger,
    TriggerReason,
    _failure,
    onboard_fleet,
    refresh_serving_catalog,
)
from arbora.fleet.onboarding_capture import (
    FleetEndpoint,
    _child_auth,
    configured_fleet_endpoints,
    self_served_connectors,
)
from arbora.fleet.onboarding_machine import (
    OnboardingEvent,
    OnboardingState,
    transition,
)
from arbora.fleet.release_gate import install_release_gate
from arbora.fleet.release_record import ReleaseRecorder
from arbora.fleet.server_registry import registry_faults, registry_view
from arbora.fleet.smoke_sweep import FleetSmokeService
from arbora.security.error_surface import carry_errors

logger = logging.getLogger(__name__)


#: How often the boot thread re-runs a pass after the first.
PASS_INTERVAL_S = 1800.0
#: How soon the next pass follows one that left a connector out, by how many of them
#: came in a row (ARBORA-FLEET-R041.24). Six passes in the first hour stay inside the
#: engine's import limit for one connector.
INCOMPLETE_PASS_S = (15.0, 60.0, 240.0, 960.0)
#: How soon a registry that holds a fault is read again.
FAULT_RETRY_S = 60.0


#: A burst of handshakes for one connector inside this window is one pass.
HANDSHAKE_DEBOUNCE_S = 2.0


#: Retry delays double from the base up to the cap, for at most this many tries.
RETRY_BASE_S = 5.0


RETRY_CAP_S = 300.0


RETRY_MAX_ATTEMPTS = 6


#: The slow-retry period out of ``failed``, once the process lease is Live (R080.2).
SLOW_RETRY_S = 60.0


#: The states in which a new handshake joins the worker that is already running.
_JOINABLE = frozenset({OnboardingState.DEBOUNCING, OnboardingState.RUNNING})


#: The engine code that holds a large pack shrink for operator approval.
MASS_WITHDRAWAL_CODE = "PACK_MASS_WITHDRAWAL"


@dataclass(slots=True)
class FleetOnboardingService:
    """The boot-time background pass and its periodic renewal."""

    onboarding: FleetOnboarding
    multiplexer: Any
    served_url: str = ""
    interval_s: float = PASS_INTERVAL_S
    stop: threading.Event = field(default_factory=threading.Event)
    #: The scheduled smoke sweep, ticked beside each pass (ARBORA-FLEET-R053).
    smoke: FleetSmokeService | None = None
    #: Called after every successful pass (ARBORA-FLEET-R099.3): the admitted
    #: set may have grown, so the pass's last act re-evaluates whatever listens
    #: to admission. A listener failure is logged, never a pass failure.
    after_pass: Callable[[], Awaitable[None]] | None = None
    #: Binds the server registry again while it holds a fault (ARBORA-FLEET-R101.18).
    rebind: Callable[[], object] | None = None
    #: How many passes in a row left a connector out.
    incomplete: int = 0

    def endpoints(self) -> tuple[FleetEndpoint, ...]:
        exclude = {*self_served_connectors(), *self._skipped()}
        return fleet_endpoints(exclude=exclude)

    def _skipped(self) -> Collection[str]:
        return getattr(self.multiplexer, "_skip_servers", None) or ()

    def _note_outcome(self, report: OnboardingReport, fleet: list[str]) -> None:
        if not self._left_out(report, fleet):
            self.incomplete = 0

    async def run_pass(self) -> OnboardingReport:
        self.incomplete += 1  # until this pass brought every connector in
        endpoints = self.endpoints()
        report = await onboard_fleet(
            self.onboarding,
            endpoints,
            served_url=self.served_url,
            admitted=self.multiplexer.admitted_connectors(),
        )
        fleet = [item.name for item in endpoints]
        await refresh_serving_catalog(self.multiplexer, report, fleet)
        self.multiplexer._fleet_onboarding = merge_handshake_records(
            report.as_dict(), self.onboarding.handshake
        )
        self._publish_admission(report, fleet)
        self._note_outcome(report, fleet)
        logger.info("fleet onboarding pass: %s", report.as_dict())
        return report

    def _left_out(self, report: OnboardingReport, fleet: list[str]) -> set[str]:
        """The connectors this pass did not bring in: failed, or not held by the engine."""
        from arbora.fleet.takeover_service import taken_over_names

        held = self.multiplexer.admitted_connectors()
        return ({*report.failed, *fleet} - held) - taken_over_names()

    def next_delay(self) -> float:
        """The wait before the next pass; soon after a pass that left a connector out."""
        if not self.incomplete:
            return self.interval_s
        steps = (*INCOMPLETE_PASS_S, self.interval_s)
        return min(self.interval_s, steps[min(self.incomplete, len(steps)) - 1])

    def _publish_admission(self, report: OnboardingReport, fleet: list[str]) -> None:
        """Count what this pass left registered, served and refused (ARBORA-FLEET-R040.5)."""
        from arbora.fleet.catalog_composition import rejection_codes
        from arbora.fleet.takeover_service import report_takeovers, taken_over_names
        from arbora.observability.gateway_metrics import publish_fleet_admission_gauges

        unproven = taken_over_names()
        refused = {
            name: code
            for name, code in rejection_codes(report.failed).items()
            if name not in unproven
        }
        publish_fleet_admission_gauges(
            fleet, self.multiplexer.admitted_connectors(), refused
        )
        report_takeovers()

    def passes(self) -> Iterator[None]:
        """Yield before each pass: one now, then one per interval until stopped."""

        yield
        while not self._stopped_before_next_pass():
            yield

    def _stopped_before_next_pass(self) -> bool:
        """Wait for the next pass; a repaired registry starts it at once."""
        left = self.next_delay()
        while left > 0:
            step = min(left, FAULT_RETRY_S) if registry_faults() else left
            if self.stop.wait(step):
                return True
            left -= step
            if self._repaired():
                return False
        return self.stop.is_set()

    def _repaired(self) -> bool:
        """Bind a faulted registry again; return whether its faults are gone."""
        if self.rebind is None or not registry_faults():
            return False
        self.rebind()
        return not registry_faults()

    def run_forever(self) -> None:
        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session

        session = self.onboarding.session
        with use_actor(session.actor), use_session(session):
            for _ in self.passes():
                self._run_pass_safely()

    def _run_pass_safely(self) -> None:
        try:
            asyncio.run(self._run_pass_scoped())
        except Exception as exc:  # serving must outlive any onboarding fault
            logger.warning("fleet onboarding pass failed: %s", exc, exc_info=True)
        if self.smoke is not None:
            try:
                asyncio.run(self.smoke.tick())
            except Exception as exc:  # a failed sweep never stops onboarding
                logger.warning("fleet smoke sweep failed: %s", exc, exc_info=True)

    async def _fire_after_pass(self) -> None:
        """The pass's last act (ARBORA-FLEET-R099.3): re-evaluate listeners.

        The admitted set may have grown, so whatever listens to admission
        runs after the pass; a listener failure is logged, never a pass
        failure.
        """
        if self.after_pass is None:
            return
        try:
            await self.after_pass()
        except Exception as exc:
            logger.warning("post-pass listener failed: %s", exc, exc_info=True)

    async def _run_pass_scoped(self) -> OnboardingReport:
        from arbora.epistemic import temporary_client_scope

        # The pass runs on a short-lived loop in this worker thread. Its EG
        # transports are scoped to it, so they never displace the serving
        # loop's pool clients or outlive the loop (ARBORA-FLEET-R041.18).
        async with temporary_client_scope():
            report = await self.run_pass()
            await self._fire_after_pass()
            return report

    def start(self) -> threading.Thread:
        thread = threading.Thread(
            target=carry_errors(self.run_forever), name="fleet-onboarding", daemon=True
        )
        thread.start()
        return thread


def merge_handshake_records(
    snapshot: dict[str, Any], records: Mapping[str, dict[str, Any]]
) -> dict[str, Any]:
    """Add each connector's handshake record to its R040 surface entry."""

    surfaces = dict(snapshot.get("surfaces", {}))
    for name, record in records.items():
        surfaces[name] = {**surfaces.get(name, {}), "onboarding": dict(record)}
    return {**snapshot, "surfaces": surfaces}


def _digest_rows(rows: Any) -> str:
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, default=str).encode()
    ).hexdigest()


def handshake_catalog_digest(
    tools: Sequence[Any],
    prompts: Sequence[Any] = (),
    resources: Sequence[Any] = (),
    declaration: str = "",
    failures: Sequence[str] = (),
) -> str:
    """A content digest of the served lists and the data-source declaration.

    Covers each tool (name and input schema), prompt (name, description,
    arguments, tags, meta) and resource (uri, mime type) the server lists, plus
    the body of ``connector://resources``. The ``serverInfo`` version is not an
    input: a release that changes nothing served changes nothing here.
    """

    def dump(item: Any) -> Any:
        if hasattr(item, "model_dump"):
            return item.model_dump(mode="json", by_alias=True, exclude_none=True)
        return str(item)

    return _digest_rows(
        {
            "tools": sorted(
                (
                    str(getattr(t, "name", "")),
                    getattr(t, "inputSchema", None),
                    getattr(t, "meta", None) or getattr(t, "_meta", None),
                )
                for t in tools
            ),
            "prompts": sorted(_digest_rows(dump(p)) for p in prompts),
            "resources": sorted(_digest_rows(dump(r)) for r in resources),
            "declaration": declaration,
            # A failed optional discovery call is distinct from an empty
            # surface.  Keep only bounded exception type markers: the digest
            # must never carry transport text, credentials, or endpoint data.
            "failures": sorted(set(str(marker)[:80] for marker in failures)),
        }
    )


async def served_catalog_digest(session: Any, tools: Sequence[Any]) -> str:
    """Digest the lists and resources a live session serves (R041.8).

    A list or read the server does not support still counts as an empty
    surface, while its failed discovery is retained in the content digest so
    a transient failure cannot masquerade as an unchanged empty surface.
    """

    failures: list[str] = []

    async def optional(call: Any, attr: str, surface: str) -> list[Any]:
        try:
            return list(getattr(await call(), attr))
        except Exception:
            logger.debug("optional failed", exc_info=True)
            # Do not let a transient discovery/read error masquerade as an
            # empty, unchanged surface.  The next handshake must produce a
            # different digest and drive the existing recapture path.
            failures.append(f"{surface}:discovery_failed")
            return []

    prompts = await optional(session.list_prompts, "prompts", "prompts")
    resources = await optional(session.list_resources, "resources", "resources")
    declaration = ""
    if any(str(getattr(r, "uri", "")) == RESOURCES_URI for r in resources):
        try:
            result = await session.read_resource(RESOURCES_URI)
            declaration = "".join(
                str(getattr(c, "text", "") or "") for c in result.contents
            )
        except Exception:
            logger.warning("served_catalog_digest failed", exc_info=True)
            failures.append("declaration:read_failed")
            declaration = ""
    return handshake_catalog_digest(
        tools, prompts, resources, declaration, failures=failures
    )


@dataclass(slots=True)
class _Handshake:
    seq: int
    server_version: str
    digest: str
    reason: TriggerReason = "handshake"


@dataclass(slots=True)
class HandshakeOnboarder:
    """Schedules one onboarding pass per completed connector handshake.

    ``notify`` is called by the multiplexer after ``initialize`` and the list
    calls. It only records the handshake and starts (or joins) a worker
    thread, so it never blocks the session or tool serving (R041.7). A burst
    of handshakes for one connector coalesces into one pass. A failed pass is
    logged, recorded per connector, shown in the surface report and retried
    with bounded exponential backoff that resets on success (R041.9). A pass
    held for the mass-withdrawal approval is not retried (R041.10).
    """

    onboarding: FleetOnboarding
    multiplexer: Any
    endpoints: Callable[[], Sequence[FleetEndpoint]]
    debounce_s: float = HANDSHAKE_DEBOUNCE_S
    retry_base_s: float = RETRY_BASE_S
    retry_cap_s: float = RETRY_CAP_S
    max_attempts: int = RETRY_MAX_ATTEMPTS
    stop: threading.Event = field(default_factory=threading.Event)
    #: Waits ``seconds`` and returns True when stopped; replaced in tests.
    wait: Callable[[float], bool] | None = None
    passes_run: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _latest: dict[str, _Handshake] = field(default_factory=dict)
    _active: dict[str, threading.Thread] = field(default_factory=dict)
    _seq: int = 0
    _state_lock: threading.RLock = field(default_factory=threading.RLock)

    def notify(
        self,
        connector: str,
        *,
        server_version: str,
        digest: str,
        reason: TriggerReason = "handshake",
    ) -> None:
        """Record a completed handshake and schedule one pass; never raises."""

        try:
            with self._lock:
                self._seq += 1
                info = _Handshake(self._seq, server_version, digest, reason)
                self._latest[connector] = info
                if connector in self._active:
                    # Joined to the running worker: Debouncing coalesces and
                    # Running joins; Backoff keeps waiting and uses ``info``.
                    if self._state(connector) in _JOINABLE:
                        self._record(connector, info, OnboardingEvent.REGISTERED, 0, "")
                    return
                state = self._state(connector)
                if state is OnboardingState.IDLE:
                    self._record(connector, info, OnboardingEvent.REGISTERED, 0, "")
                elif state is OnboardingState.AWAITING_APPROVAL:
                    # A new handshake after the operator's decision is the
                    # approval: the pass runs again and is held again if it
                    # still is not approved.
                    self._record(connector, info, OnboardingEvent.APPROVED, 0, "")
                elif state is OnboardingState.FAILED:
                    if self._lease_live():
                        self._record(
                            connector, info, OnboardingEvent.AUTHORITY_LIVE, 0, ""
                        )
                        self._record(
                            connector, info, OnboardingEvent.RETRY_ELAPSED, 0, ""
                        )
                    else:
                        return  # the slow retry waits for the live lease
                thread = threading.Thread(
                    target=carry_errors(self._work),
                    args=(connector,),
                    name=f"handshake-onboard-{connector}",
                    daemon=True,
                )
                self._active[connector] = thread
            thread.start()
        except Exception as exc:  # serving must outlive any onboarding fault
            logger.warning(
                "handshake onboarding of %s not scheduled: %s",
                connector,
                exc,
                exc_info=True,
            )

    def drain(self, timeout: float = 10.0) -> None:
        """Join every running worker; for shutdown and tests."""

        for thread in list(self._active.values()):
            thread.join(timeout)

    def _sleep(self, seconds: float) -> bool:
        return (self.wait or self.stop.wait)(seconds)

    def _state(self, connector: str) -> OnboardingState:
        raw = self.onboarding.handshake.get(connector, {}).get("state", "idle")
        try:
            return OnboardingState(raw)
        except ValueError:
            return OnboardingState.IDLE

    def _lease_live(self) -> bool:
        """True while the process credential lease is Live (ARBORA-IDENTITY-R027.1)."""

        from arbora.security.actor_context import LeaseState

        actor = getattr(self.onboarding.session, "actor", None)
        lease = getattr(actor, "credential_lease", None)
        state = getattr(lease, "state", None)
        return lease is None or state is LeaseState.LIVE

    def _work(self, connector: str) -> None:
        try:
            self._loop(connector)
        except Exception as exc:
            logger.warning(
                "handshake onboarding of %s crashed: %s", connector, exc, exc_info=True
            )
        finally:
            with self._lock:
                self._active.pop(connector, None)

    def _info(self, connector: str) -> _Handshake:
        with self._lock:
            return self._latest[connector]

    def _loop(self, connector: str) -> None:
        if self._state(connector) is OnboardingState.DEBOUNCING:
            if self._sleep(self.debounce_s):
                return
            self._record(
                connector,
                self._info(connector),
                OnboardingEvent.DEBOUNCE_ELAPSED,
                0,
                "",
            )
        attempts: int | None = 0
        while attempts is not None:
            attempts = self._step(connector, attempts)

    def _step(self, connector: str, attempts: int) -> int | None:
        """One pass of the loop: the attempts to carry on with, or ``None`` when done."""
        info = self._info(connector)
        endpoint = next((e for e in self.endpoints() if e.name == connector), None)
        if endpoint is None:
            return None  # not a fleet endpoint: nothing to onboard
        status, error = self._attempt(endpoint, info)
        self.passes_run += 1
        if status == "ok":
            return self._after_ok(connector, info, error)
        attempts += 1
        if status == "held":
            self._record(connector, info, OnboardingEvent.HELD, attempts, error)
            return None
        return self._after_error(connector, info, error, attempts)

    def _after_ok(self, connector: str, info: _Handshake, outcome: str) -> int | None:
        """A pass succeeded: finish, or debounce and run again after a newer handshake."""
        self._record(connector, info, OnboardingEvent.PASS_OK, 0, "", outcome=outcome)
        with self._lock:
            if self._latest[connector].seq == info.seq:
                self._active.pop(connector, None)
                return None
        # A newer handshake arrived mid-pass: debounce and run again.
        newest = self._info(connector)
        self._record(connector, newest, OnboardingEvent.REGISTERED, 0, "")
        if self._sleep(self.debounce_s):
            return None
        self._record(connector, newest, OnboardingEvent.DEBOUNCE_ELAPSED, 0, "")
        return 0

    def _after_error(
        self, connector: str, info: _Handshake, error: str, attempts: int
    ) -> int | None:
        """A pass failed: back off and retry, or wait out a dead lease from ``failed``."""
        delay = min(self.retry_cap_s, self.retry_base_s * 2 ** (attempts - 1))
        self._record(connector, info, OnboardingEvent.PASS_ERR, attempts, error, delay)
        if self._state(connector) is OnboardingState.FAILED:
            return 0 if self._await_live_lease(connector, info) else None
        if self._sleep(delay):
            return None
        self._record(connector, info, OnboardingEvent.RETRY_ELAPSED, attempts, "")
        return attempts

    def _await_live_lease(self, connector: str, info: _Handshake) -> bool:
        """The slow-retry edge out of ``failed``: wait for a Live lease, then retry."""

        while True:
            period = SLOW_RETRY_S * (1 + 0.2 * random.random())  # nosec B311 - jitter only, not security
            if self._sleep(period):
                return False
            if self._lease_live():
                self._record(connector, info, OnboardingEvent.AUTHORITY_LIVE, 0, "")
                self._record(connector, info, OnboardingEvent.RETRY_ELAPSED, 0, "")
                return True

    def _attempt(self, endpoint: FleetEndpoint, info: _Handshake) -> tuple[str, str]:
        """Run one pass; return ``("ok", outcome)``, ``("held", e)`` or ``("error", e)``."""

        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session

        session = self.onboarding.session
        trigger = OnboardingTrigger(endpoint.name, info.reason, info.digest)
        try:
            with use_actor(session.actor), use_session(session):
                outcome = asyncio.run(self._pass(endpoint, info, trigger))
        except Exception as exc:
            if getattr(
                exc, "code", None
            ) == MASS_WITHDRAWAL_CODE or MASS_WITHDRAWAL_CODE in str(exc):
                logger.warning(
                    "%s: handshake pass awaits mass-withdrawal approval", endpoint.name
                )
                return "held", _failure(exc)
            logger.warning(
                "%s: handshake onboarding failed: %s", endpoint.name, exc, exc_info=True
            )
            return "error", _failure(exc)
        return "ok", outcome

    async def _pass(
        self, endpoint: FleetEndpoint, info: _Handshake, trigger: OnboardingTrigger
    ) -> str:
        from arbora.epistemic import temporary_client_scope

        # The pass runs on a fresh ``asyncio.run`` loop in this worker thread,
        # not the serving loop. Its EG transports are scoped to that loop, so
        # a pack-changing handshake never displaces, or fails on, the serving
        # loop's live pool clients (ARBORA-FLEET-R041.18).
        async with temporary_client_scope():
            return await self.onboarding.handshake_pass(
                endpoint,
                auth=_child_auth(self.onboarding.config),
                trigger=trigger,
                server_version=info.server_version,
            )

    def _record(
        self,
        connector: str,
        info: _Handshake,
        event: OnboardingEvent,
        attempts: int,
        error: str,
        retry_in_s: float | None = None,
        *,
        outcome: str = "",
    ) -> None:
        """The only caller of ``transition``: apply ``event`` and record the result."""

        with self._state_lock:
            state = transition(
                self._state(connector),
                event,
                attempts_left=attempts < self.max_attempts,
                lease_live=self._lease_live(),
            )
            record: dict[str, Any] = {
                "reason": info.reason,
                "state": state.value,
                "attempts": attempts,
                "server_version": info.server_version,
                "catalog_digest": info.digest,
            }
            if outcome:
                record["outcome"] = outcome
            if error:
                record["error"] = error
            if retry_in_s is not None:
                record["retry_in_s"] = retry_in_s
            self.onboarding.handshake[connector] = record
            current = self.multiplexer._fleet_onboarding
            self.multiplexer._fleet_onboarding = merge_handshake_records(
                dict(current or {}), {connector: record}
            )


def fleet_endpoints(*, exclude: Collection[str] = ()) -> tuple[FleetEndpoint, ...]:
    """The connectors to onboard: the registry of record, else the fleet file."""
    registered = registered_fleet_endpoints(exclude=exclude)
    if registered is not None:
        return registered
    return configured_fleet_endpoints(exclude=exclude)


def _may_import(registration: Any) -> bool:
    """A connector without a release record imports nothing until a connection proved it
    (ARBORA-FLEET-R101.19)."""
    return registration.kind == "connector" and (
        registration.takeover is None or registration.proven
    )


def registered_fleet_endpoints(
    *, exclude: Collection[str] = ()
) -> tuple[FleetEndpoint, ...] | None:
    """The connector endpoints of the registry of record, or ``None`` with no registry.

    Only an enabled connector is onboarded: it proves itself with release
    evidence and imports a pack. An external or pending server imports none
    (ARBORA-FLEET-R101.10).
    """
    view = registry_view()
    if view is None or not view.loaded:
        return None
    found = (
        FleetEndpoint(name=r.name, url=r.url)
        for r in view.snapshot()
        if _may_import(r)
        and r.desired == "enabled"
        and r.transport == "streamable-http"
        and r.name not in exclude
    )
    return tuple(sorted(found, key=lambda e: e.name))


#: The fault sources of :attr:`ServerRegistryView.faults`.
_REGISTRY, _FLEET_FILE, _MANIFEST = "server_registry", "fleet_file", "manifest"
_TAKEOVER = "takeover"


def _next_view(last: Any) -> Any:
    """An empty view that keeps the read tools which the last view knew."""
    from arbora.fleet.server_registry import ServerRegistryView

    view = ServerRegistryView()
    if last is not None:
        view.takeover_reads = last.takeover_reads
    return view


def bind_server_registry(
    engine: Any, session: Any, multiplexer: Any, seed_file: Any = None
) -> Any:
    """Compose the registry of record, seed it from the fleet file and install it.

    The seed never undoes a run-time change. A failed read keeps the last read state;
    with no state read yet, every server is pending (fail closed). A failed seed keeps
    the records that were read. Each fault is named in the view, and the next pass
    tries again (ARBORA-FLEET-R101.18).
    """
    from arbora.fleet.server_admin import ServerAdmin, install_server_admin
    from arbora.fleet.server_registry import ServerRegistry, install_registry_view

    last = registry_view()
    view = _next_view(last)
    registry = ServerRegistry(
        engine,
        view,
        reserved=lambda: frozenset(
            {*self_served_connectors(), *(multiplexer._skip_servers or ())}
        ),
    )
    try:
        registry.load()
    except Exception as exc:
        logger.error("server registry not read: %s", exc, exc_info=True)
        kept = last if last is not None and last.loaded else view
        kept.faults[_REGISTRY] = _fault(exc)
        install_registry_view(kept)
        return None
    _seed_registry(registry, view, multiplexer, seed_file)
    install_registry_view(view)
    install_server_admin(ServerAdmin(registry, multiplexer, session))
    return registry


def _fault(exc: Exception) -> str:
    """The stable code of a fault, else its type; never its text."""
    return str(getattr(exc, "code", "") or type(exc).__name__)


def _settle_takeovers(registry: Any, view: Any, entries: Any, packages: Any) -> None:
    """End the takeovers that the file changed; a fault means the file is not known."""
    if not view.faults:
        registry.settle_takeovers(entries, packages)


def _seed_registry(
    registry: Any, view: Any, multiplexer: Any, seed_file: Any = None
) -> None:
    """Bring the fleet file into a registry that was read; a fault keeps what it holds."""
    from arbora.fleet.mcp_catalog import parse_mcp_servers

    path = seed_file if seed_file is not None else _fleet_file()
    if path is None or not path.is_file():
        return
    try:
        entries = parse_mcp_servers(path.read_bytes())
        packages = _manifest_packages(view.faults)
        registry.seed(
            entries,
            connectors=multiplexer.admitted_connectors() | _installed_connectors(),
            packages=packages,
        )
        _settle_takeovers(registry, view, entries, packages)
    except Exception as exc:
        logger.error("fleet file not taken into the registry: %s", exc, exc_info=True)
        view.faults[_FLEET_FILE] = _fault(exc)


def _decide_takeovers(registry: Any, engine: Any, session: Any) -> None:
    """Take over the connectors without a release record, once (ARBORA-FLEET-R101.19).

    A failed read decides nothing: it is a fault, and the next bind tries again.
    """
    from arbora.fleet.takeover_service import decide_takeovers, report_takeovers

    view = registry_view()
    if registry is None or view is None:
        return
    try:
        decide_takeovers(
            registry, view, lambda names: _stored_packs(engine, session, names)
        )
    except Exception as exc:
        logger.error("connectors not taken over: %s", exc, exc_info=True)
        view.faults[_TAKEOVER] = _fault(exc)
    report_takeovers()


def _stored_packs(engine: Any, session: Any, names: tuple[str, ...]) -> frozenset[str]:
    """The connectors in ``names`` whose pack the engine holds."""
    from medulla.generated.connector_pack import ConnectorPackStatusRequest

    from arbora.epistemic import temporary_client_scope
    from arbora.semantic_content import pack_is_stored
    from arbora.semantic_provisioning import bind_session_graph, session_context

    graph = str(session.graph)
    tenant = str(session_context(session)["tenant"])

    async def stored(name: str) -> bool:
        client = engine.graph_compute.for_graph(graph).async_client
        request = ConnectorPackStatusRequest(connector=name, tenant_id=tenant)
        return await pack_is_stored(client, request, graph)

    async def read_all() -> frozenset[str]:
        async with temporary_client_scope():
            with bind_session_graph(graph):
                return frozenset([name for name in names if await stored(name)])

    return asyncio.run(read_all())


def _bind_and_apply_registry(engine: Any, session: Any, multiplexer: Any) -> None:
    """Bind the registry and mount its servers; an unread registry mounts none."""
    from arbora.observability.gateway_metrics import publish_fleet_faults

    mounted = _registered()
    registry = bind_server_registry(engine, session, multiplexer)
    _decide_takeovers(registry, engine, session)
    publish_fleet_faults(registry_faults())
    _mount_changes(multiplexer, registry, mounted)


def _mount_changes(multiplexer: Any, registry: Any, mounted: Mapping[str, Any]) -> None:
    """Mount what the bind changed; an unread registry mounts nothing."""
    if registry is not None:
        _apply_registered(multiplexer, mounted)


def _registered() -> dict[str, Any]:
    """The registrations of the installed registry view, by server name."""
    view = registry_view()
    return {} if view is None else {item.name: item for item in view.snapshot()}


def _apply_registered(multiplexer: Any, mounted: Mapping[str, Any]) -> None:
    """Make the running catalog hold every registered server the engine catalog lacks.

    A server that an earlier bind ``mounted`` with the same registration keeps its
    running child.
    """
    engine_held = multiplexer.admitted_connectors()

    def missing(item: Any) -> bool:
        served = item.kind == "connector" and item.name in engine_held
        return (
            item.desired == "enabled" and not served and item != mounted.get(item.name)
        )

    async def apply_all() -> None:
        for registration in filter(missing, _registered().values()):
            await multiplexer.apply_registration(
                registration.name, registration.child_config()
            )

    asyncio.run(apply_all())


def _fleet_file() -> Any:
    from arbora.core.settings import mcp_config_path

    return mcp_config_path()


def _installed_connectors() -> frozenset[str]:
    from scion_sdk.connector import installed_connectors

    try:
        return frozenset(resolved.name for resolved in installed_connectors())
    except Exception as exc:  # an unreadable package set names no connector
        logger.warning("installed connectors unreadable: %s", exc, exc_info=True)
        return frozenset()


def _manifest_packages(faults: dict[str, str]) -> dict[str, str]:
    """The package of each server the workspace manifest lists as a connector.

    A manifest that cannot be read names none and is a fault. The servers stay pending
    until a pass reads it (ARBORA-FLEET-R101.17).
    """
    from arbora.fleet.coverage import FleetCoverageError, registered_connectors

    try:
        return {c.server: c.repo for c in registered_connectors()}
    except FleetCoverageError as exc:
        logger.error("the connector manifest names no connector: %s", exc)
        faults[_MANIFEST] = str(exc)
        return {}


def configured_served_url() -> str:
    """The MCP URL Arbora serves at, from ``ARBORA_SERVED_MCP_URL``."""

    return str(read_env("ARBORA_SERVED_MCP_URL") or "")


def start_fleet_onboarding(
    *,
    gateway: Any,
    engine: Any,
    session: Any,
    multiplexer: Any,
    virtual_catalog: Any,
    declarations: Declarations,
    action_policies: ActionPolicies,
    served_url: str | None = None,
    smoke_service: FleetSmokeService | None = None,
    spawn_worker: Callable[[tuple[str, ...]], Any] | None = None,
    feature_schema: Callable[[str], Mapping[str, Any]] | None = None,
    renew_authority: Any = None,
    after_pass: Callable[[], Awaitable[None]] | None = None,
) -> threading.Thread | None:
    """Start the background onboarding service; never raise into boot.

    ``served_url`` defaults to :func:`configured_served_url`. Without it, the
    self-served registrations renew at their live URL. ``renew_authority`` is
    the host's renewing hook (``near_expiry()`` and ``async renew()``) the
    long pass renews between imports (ARBORA-FLEET-R041.20.1); without it the
    pass never renews. ``after_pass`` runs after every successful pass
    (ARBORA-FLEET-R099.3); its failures are logged, never a pass failure.
    """

    if getattr(engine, "graph_compute", None) is None or multiplexer is None:
        logger.warning("fleet onboarding disabled: no engine or multiplexer")
        return None
    bind_scope = getattr(virtual_catalog, "bind_scope", None)
    if callable(bind_scope):
        bind_scope(str(session.tenant), str(session.graph))
    from arbora.fleet.host_composition import (
        compose_onboarding_ports,
        declare_data_prep_at_boot,
    )

    _bind_and_apply_registry(engine, session, multiplexer)
    ports = compose_onboarding_ports(
        gateway, engine, session, spawn=spawn_worker, feature_schema=feature_schema
    )
    declare_data_prep_at_boot(engine, session)
    service = FleetOnboardingService(
        onboarding=FleetOnboarding(
            engine=engine,
            session=session,
            declarations=declarations,
            action_policies=action_policies,
            virtual_catalog=virtual_catalog,
            definition_admission=ports.definition_admission,
            config=multiplexer.fleet.config,
            release_recorder=ReleaseRecorder(),
            authority=renew_authority,
        ),
        multiplexer=multiplexer,
        served_url=configured_served_url() if served_url is None else served_url,
        smoke=smoke_service,
        after_pass=after_pass,
        rebind=lambda: _bind_and_apply_registry(engine, session, multiplexer),
    )
    onboarder = HandshakeOnboarder(
        onboarding=service.onboarding,
        multiplexer=multiplexer,
        endpoints=service.endpoints,
    )
    setter = getattr(multiplexer, "set_handshake_listener", None)
    if setter is not None:
        setter(onboarder.notify)
    # Every child launch and attach passes the one release gate (ARBORA-HOST-R037.3).
    install_release_gate(service.onboarding.release_gate)
    return service.start()
