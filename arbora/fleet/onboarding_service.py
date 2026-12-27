"""The onboarding service, the handshake onboarder and the served catalog digest (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import threading
import time
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

from arbora.access.action_policy import ActionPolicies
from arbora.core.answer_json import answer_default
from arbora.core.environment import read_env
from arbora.fleet.child_lists import list_all_prompts, list_all_resources
from arbora.fleet.declarations import (
    RESOURCES_URI,
    Declarations,
)
from arbora.fleet.not_ready import (
    awaits_approval,
    bind_work,
    note_stopped,
    note_through,
)
from arbora.fleet.onboarding import (
    FleetOnboarding,
    OnboardingTrigger,
    TriggerReason,
    _failure,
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
from arbora.fleet.onboarding_pass import OnboardingReport, onboard_fleet
from arbora.fleet.pack_overview import read_overview
from arbora.fleet.pack_projection import (
    failed_projection,
    late_projection,
    projection_of,
)
from arbora.fleet.pack_showing import ShowState
from arbora.fleet.release_gate import install_release_gate
from arbora.fleet.release_proof import failed_proof
from arbora.fleet.release_record import ReleaseRecorder
from arbora.fleet.server_registry import registry_faults, registry_view
from arbora.fleet.serving_catalog import ServingCatalog
from arbora.fleet.smoke_sweep import FleetSmokeService
from arbora.fleet.tool_rows import listed_digest
from arbora.observability.boot_phases import boot_mark
from arbora.security.error_surface import carry_errors

logger = logging.getLogger(__name__)


#: How often the boot thread re-runs a pass after the first.
PASS_INTERVAL_S = 1800.0
#: How soon a registry that holds a fault is read again.
FAULT_RETRY_S = 60.0
#: How soon a server that answered late gets its pass.
WAKE_STEP_S = 1.0


#: A burst of handshakes for one connector inside this window is one pass.
HANDSHAKE_DEBOUNCE_S = 2.0


#: Retry delays double from the base up to the cap, for at most this many tries.
RETRY_BASE_S = 5.0


RETRY_CAP_S = 300.0


RETRY_MAX_ATTEMPTS = 6


#: The slow-retry period out of ``failed``, once the process lease is Live (R080.2).
SLOW_RETRY_S = 60.0


#: A connector that kept its release for this long has not changed "in a row".
CHANGES_FORGOTTEN_S = 1800.0


#: The states in which a new handshake joins the worker that is already running.
_JOINABLE = frozenset({OnboardingState.DEBOUNCING, OnboardingState.RUNNING})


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
    #: Set once the catalog can be read; the pass imports before that.
    catalog_ready: Callable[[], bool] = lambda: True
    #: The connectors that the running pass still has to finish.
    in_hand: ConnectorsInHand = field(default_factory=lambda: ConnectorsInHand())
    #: Starts the next pass at once, for a server that answered late.
    wake: threading.Event = field(default_factory=threading.Event)
    #: Binds the server registry again while it holds a fault (ARBORA-FLEET-R101.18).
    rebind: Callable[[], object] | None = None
    #: What the last pass did not finish; the engine may serve it already.
    _unfinished: set[str] = field(default_factory=set)
    #: Imported, and not in the catalog when the last pass ended.
    _not_shown: set[str] = field(default_factory=set)
    #: How soon the next pass looks for those; it doubles up to the interval.
    _look_again_s: float = FAULT_RETRY_S

    def endpoints(self) -> tuple[FleetEndpoint, ...]:
        exclude = {*self_served_connectors(), *self._skipped()}
        return fleet_endpoints(exclude=exclude)

    def _skipped(self) -> Collection[str]:
        return getattr(self.multiplexer, "_skip_servers", None) or ()

    def _follow(self, serving: ServingCatalog, report: OnboardingReport) -> None:
        """Pass on what the running pass has reached."""
        self._publish(report)
        serving.follow(report)
        self.in_hand.give_back(report.through)
        self._tell_imported(report)
        if report.onboarded:
            boot_mark(f"connectors_stored_{len(report.onboarded)}")

    def _tell_imported(self, report: OnboardingReport) -> None:
        if report.imported:  # nothing more can be imported now
            self.multiplexer.fleet.connectors_imported.set()

    async def run_pass(self) -> OnboardingReport:
        self.wake.clear()
        endpoints = self.endpoints()
        names = [item.name for item in endpoints]
        serving = ServingCatalog(
            self.multiplexer,
            names,
            self.catalog_ready,
            held=self._held_now,
            missing=self._note_missing,
        )
        self.in_hand.take(names)
        progress = partial(self._follow, serving)
        async with serving, self.in_hand:
            report = await onboard_fleet(
                self.onboarding,
                endpoints,
                served_url=self.served_url,
                admitted=self._finished(),
                progress=progress,
            )
            progress(report)
        self.multiplexer.fleet.connectors_imported.set()
        self._name_missing(serving, report)
        # One that the catalog holds with the pack before this one is not finished.
        old = self._not_shown & self.multiplexer.admitted_connectors()
        self._end_pass({*report.failed, *old})
        logger.info("fleet onboarding pass: %s", report.as_dict())
        return report

    def _name_missing(self, serving: ServingCatalog, report: OnboardingReport) -> None:
        """Show in the status which imported connectors the catalog lacks, and why."""
        self._not_shown = serving.shows.among(ShowState.FAILED, ShowState.LATE)
        surfaces = self.onboarding.surfaces
        report.surfaces |= {name: surfaces[name] for name in self._not_shown}
        self._publish(report)

    async def _held_now(self) -> Mapping[str, Any]:
        """What the engine holds of every pack at this moment."""
        from arbora.security.anonymous import session_context
        from arbora.semantic_provisioning import bind_session_graph

        session = self.onboarding.session
        tenant, graph = str(session_context(session)["tenant"]), str(session.graph)
        with bind_session_graph(graph):
            return await read_overview(self.onboarding.tenant_client, tenant, graph)

    def _note_missing(self, name: str, state: ShowState, row: Any) -> None:
        """Say in the status of the connector why the catalog does not show it."""
        graph = str(self.onboarding.session.graph)
        note = (
            failed_projection(name, projection_of(row), graph)
            if state is ShowState.FAILED
            else late_projection(name, graph)
        )
        self.onboarding.surfaces.setdefault(name, {}).update(note)
        logger.warning("%s is imported and not in the catalog: %s", name, state.value)

    def _finished(self) -> set[str]:
        """The connectors that the catalog serves and that this start has confirmed."""
        known = self.onboarding.declarations
        return {
            name
            for name in self.multiplexer.admitted_connectors()
            if name not in self._unfinished and known.deployed_pack(name) is not None
        }

    def _end_pass(self, unfinished: set[str]) -> None:
        self._unfinished = unfinished
        if not unfinished:  # who answered late was taken along by this pass
            self.wake.clear()

    def _publish(self, report: OnboardingReport) -> None:
        """Show how far the pass is; a finished connector needs no other one."""
        self.multiplexer._fleet_onboarding = merge_handshake_records(
            report.as_dict(), self.onboarding.handshake
        )

    def passes(self) -> Iterator[None]:
        """Yield before each pass: one now, then one per interval until stopped."""

        yield
        while not self._stopped_before_next_pass():
            yield

    def _due(self) -> bool:
        return bool(self._repaired() or self.wake.is_set())

    def _record_waiting_releases(self) -> None:
        """Last of all: each record keeps the engine from other work for a while."""
        if self.multiplexer.fleet.own_packs_tried.is_set():
            self._record_what_waits()

    def _record_what_waits(self) -> None:
        if getattr(self.onboarding.release_recorder, "waiting", False):
            self._record_releases()

    def _stopped_before_next_pass(self) -> bool:
        """Wait for the next pass; a repaired registry starts it at once."""
        left = self._until_next_pass()
        while left > 0:
            step = min(left, FAULT_RETRY_S if registry_faults() else WAKE_STEP_S)
            if self.stop.wait(step):
                return True
            left -= step
            if self._due():
                return False
            self._record_waiting_releases()
        return self.stop.is_set()

    def _until_next_pass(self) -> float:
        """The interval; soon when the engine did not show a connector, then rarer."""
        if not self._not_shown:
            self._look_again_s = FAULT_RETRY_S
            return self.interval_s
        soon = min(self._look_again_s, self.interval_s)
        self._look_again_s = soon * 2
        return soon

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
            self.in_hand.take(())  # nothing is being read any more
        self._save_bodies()
        if self.smoke is not None:
            try:
                asyncio.run(self.smoke.tick())
            except Exception as exc:  # a failed sweep never stops onboarding
                logger.warning("fleet smoke sweep failed: %s", exc, exc_info=True)

    def _save_bodies(self) -> None:
        """Keep the catalog's bodies in one record; an unchanged one is not written."""
        try:
            asyncio.run(self._save_bodies_scoped())
        except Exception as exc:  # the next start reads them one by one
            logger.warning("the component bodies are not kept: %s", exc, exc_info=True)

    async def _save_bodies_scoped(self) -> None:
        from arbora.epistemic import temporary_client_scope

        fleet = getattr(self.multiplexer, "fleet", None)
        if fleet is None:
            return
        async with temporary_client_scope():
            await fleet.catalog_reader.save_bodies()

    def _record_releases(self) -> None:
        """Record the releases that the pass has proven, when nothing else is to do."""
        if not getattr(self.onboarding.release_recorder, "pending", None):
            return
        try:
            asyncio.run(self._record_releases_scoped())
        except Exception as exc:  # they stay pending, the next pass writes them
            logger.warning("releases are not recorded: %s", exc, exc_info=True)

    async def _record_releases_scoped(self) -> None:
        from arbora.epistemic import temporary_client_scope
        from arbora.fleet.release_proof import record_proven

        async with temporary_client_scope():
            await record_proven(
                self.onboarding.release_gate(),
                interrupted=lambda: self.stop.is_set() or self.wake.is_set(),
            )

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


#: How long a call may be told that its connector is still being read.
_READING_LIMIT_S = 600.0


class ConnectorsInHand:
    """What the running pass still works on; a handshake starts no second import of it.

    The pass captures what the connector serves now. Only one that served two different
    surfaces meanwhile is told to ``again`` when the pass is through with it.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._names: set[str] = set()
        self._began = False
        self._clock, self._since = clock, clock()
        self._served: dict[str, dict[str, Callable[[], None]]] = {}

    def take(self, names: Iterable[str]) -> None:
        with self._lock:
            self._names, self._began = set(names), True
            self._since = self._clock()

    def works_on(self, connector: str) -> bool:
        """Whether the connector still has its turn; before the first pass each one has.

        A pass that hangs says so for ten minutes only. Then a person decides about a call
        that would otherwise wait for a restart of arbora.
        """
        with self._lock:
            waits = not self._began or connector in self._names
            return all((waits, self._clock() - self._since < _READING_LIMIT_S))

    def holds(self, connector: str, digest: str, again: Callable[[], None]) -> bool:
        """Whether the pass has this connector; then the handshake is only noted."""
        with self._lock:
            if connector not in self._names:
                return False
            self._served.setdefault(connector, {})[digest] = again
            return True

    def give_back(self, names: Iterable[str]) -> None:
        with self._lock:
            through = self._names.intersection(names)
            self._names -= through
            served = [self._served.pop(name, {}) for name in through]
        for digests in served:
            if len(digests) > 1:
                list(digests.values())[-1]()

    async def __aenter__(self) -> ConnectorsInHand:
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        self.give_back(tuple(self._names))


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
        json.dumps(rows, sort_keys=True, default=answer_default).encode()
    ).hexdigest()


def handshake_catalog_digest(
    tools: Sequence[Any],
    prompts: Sequence[Any] = (),
    resources: Sequence[Any] = (),
    declaration: str = "",
    failures: Sequence[str] = (),
) -> str:
    """A content digest of the served lists and the data-source declaration.

    Covers each tool (name, input schema and annotations, in which its effect travels), prompt (name, description,
    arguments, tags, meta) and resource (uri, mime type) the server lists, plus
    the body of ``connector://resources``. The ``serverInfo`` version is not an
    input: a release that changes nothing served changes nothing here.
    """

    def dump(item: Any) -> Any:
        if hasattr(item, "model_dump"):
            return item.model_dump(mode="json", by_alias=True, exclude_none=True)
        return str(item)

    def said(annotations: Any) -> Any:
        return dump(annotations) if annotations else None

    return _digest_rows(
        {
            "tools": sorted(
                (
                    str(getattr(t, "name", "")),
                    getattr(t, "inputSchema", None),
                    getattr(t, "meta", None) or getattr(t, "_meta", None),
                    said(getattr(t, "annotations", None)),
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

    async def optional(read: Any, surface: str) -> list[Any]:
        try:
            return list(await read(session))
        except Exception:
            logger.debug("optional failed", exc_info=True)
            # Do not let a transient discovery/read error masquerade as an
            # empty, unchanged surface.  The next handshake must produce a
            # different digest and drive the existing recapture path.
            failures.append(f"{surface}:discovery_failed")
            return []

    prompts = await optional(list_all_prompts, "prompts")
    resources = await optional(list_all_resources, "resources")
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


class _Changes:
    """How often the release of one connector changed in a row, for the next pause."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock, self._in_a_row, self._last = clock, 0, 0.0

    def note(self) -> None:
        now = self._clock()
        calm = now - self._last > CHANGES_FORGOTTEN_S
        self._in_a_row, self._last = 1 if calm else self._in_a_row + 1, now

    def pause_s(self, base_s: float) -> float:
        """The usual pause after one change; it doubles with each more, up to the cap."""
        doubled = min(max(self._in_a_row - 1, 0), 16)
        return float(min(RETRY_CAP_S, base_s * 2**doubled))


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
    #: Tells the time between two changes of a release; replaced in tests.
    clock: Callable[[], float] = time.monotonic
    passes_run: int = 0
    #: What the running pass works on.
    in_hand: ConnectorsInHand | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _latest: dict[str, _Handshake] = field(default_factory=dict)
    _active: dict[str, threading.Thread] = field(default_factory=dict)
    _changes: dict[str, _Changes] = field(default_factory=dict)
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

        again = partial(
            self.notify,
            connector,
            server_version=server_version,
            digest=digest,
            reason=reason,
        )
        info = _Handshake(0, server_version, digest, reason)
        if self.in_hand is None or not self.in_hand.holds(connector, digest, again):
            self._schedule(connector, info)

    def _schedule(self, connector: str, told: _Handshake) -> None:
        """Start a worker for the connector, or hand the handshake to the running one."""
        try:
            with self._lock:
                self._seq += 1
                info = replace(told, seq=self._seq)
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

    def release_changed(self, connector: str) -> None:
        """Onboard a connector again that was seen to serve another release.

        No handshake may follow by itself: the session that showed the change can stay
        open. A connector that keeps changing waits longer each time.
        """
        self.onboarding.forget_seen(connector)
        if failed_proof(connector):
            return  # it is taken out, and nothing is asked of it
        self._changes.setdefault(connector, _Changes(self.clock)).note()
        with self._lock:
            told = self._latest.get(connector, _Handshake(0, "", ""))
        self._schedule(connector, told)

    def read_soon(self, connector: str) -> None:
        """Onboard a connector that a person registered, changed or switched on.

        Nothing was asked of it yet, so the pass reads all of it. The passes that fail
        are tried again like those of a handshake (ARBORA-FLEET-R041.2.1).
        """
        self.onboarding.forget_seen(connector)
        self._schedule(connector, _Handshake(0, "", "", "registered"))

    def _pause_s(self, connector: str) -> float:
        """How long a burst of handshakes is gathered before the next pass."""
        changes = self._changes.get(connector)
        return self.debounce_s if changes is None else changes.pause_s(self.debounce_s)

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
            if self._sleep(self._pause_s(connector)):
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
        if self._sleep(self._pause_s(connector)):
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
            note_stopped(endpoint.name, exc)
            if awaits_approval(exc):
                logger.warning(
                    "%s: handshake pass awaits mass-withdrawal approval", endpoint.name
                )
                return "held", _failure(exc)
            logger.warning(
                "%s: handshake onboarding failed: %s", endpoint.name, exc, exc_info=True
            )
            return "error", _failure(exc)
        note_through(endpoint.name)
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
        FleetEndpoint(r.name, r.url, tuple(r.allowed_private_hosts))
        for r in view.snapshot()
        if r.kind == "connector"
        and r.wanted
        and r.transport == "streamable-http"
        and r.name not in exclude
    )
    return tuple(sorted(found, key=lambda e: e.name))


def unconfirmed_connectors(multiplexer: Any) -> frozenset[str]:
    """The connectors whose pack this start has not compared with the engine yet.

    ARBORA-FLEET-R041.28: the catalog of the last start names them already. They
    count as admitted once an onboarding pass has compared or imported their pack.
    """
    return frozenset(
        endpoint.name
        for endpoint in registered_fleet_endpoints() or ()
        if multiplexer.fleet.declarations.deployed_pack(endpoint.name) is None
    )


#: The fault source of an unread registry in :attr:`ServerRegistryView.faults`.
_REGISTRY = "server_registry"


def bind_server_registry(engine: Any, session: Any, multiplexer: Any) -> Any:
    """Read the registry of record under the configured servers and install it.

    A failed read keeps what the view holds: the records of the last read, and before
    the first one every configured server switched off. The fault is named in the view,
    and the caller tries again (ARBORA-FLEET-R101.18).
    """
    from arbora.fleet.configured_fleet import ConfiguredRegistry, ConfiguredView
    from arbora.fleet.fleet_start import install_configured_fleet
    from arbora.fleet.server_admin import ServerAdmin, install_server_admin

    view = registry_view()
    if not isinstance(view, ConfiguredView):
        view = install_configured_fleet(multiplexer)
    registry = ConfiguredRegistry(
        engine,
        view,
        config=multiplexer.fleet.config,
        reserved=lambda: frozenset(
            {*self_served_connectors(), *(multiplexer._skip_servers or ())}
        ),
    )
    try:
        registry.load()
    except Exception as exc:
        logger.error("server registry not read: %s", exc, exc_info=True)
        view.faults[_REGISTRY] = _fault(exc)
        return None
    view.faults.pop(_REGISTRY, None)
    admin = ServerAdmin(registry, multiplexer, session)
    view.record_proof, view.follow = admin.record_proof, admin.follow
    view.try_again = admin.try_again
    install_server_admin(admin)
    return registry


def _fault(exc: Exception) -> str:
    """The stable code of a fault, else its type; never its text."""
    return str(getattr(exc, "code", "") or type(exc).__name__)


def bind_and_apply_registry(engine: Any, session: Any, multiplexer: Any) -> bool:
    """Bind the registry and make the running catalog follow what it changed.

    Returns whether the records were read.
    """
    from arbora.fleet.release_proof import fleet_faults
    from arbora.observability.gateway_metrics import publish_fleet_faults

    mounted, before = _registered(), getattr(registry_view(), "recorded", False)
    registry = bind_server_registry(engine, session, multiplexer)
    publish_fleet_faults(fleet_faults())
    if registry is not None:
        # The first read switches the whole fleet on; one step serves all of it.
        follow = {
            True: lambda: _apply_registered(multiplexer, mounted),
            False: multiplexer.install_registered,
        }
        follow[before]()
    return registry is not None


def _registered() -> dict[str, Any]:
    """The registrations of the installed registry view, by server name."""
    view = registry_view()
    return {} if view is None else {item.name: item for item in view.snapshot()}


def _changed_names(current: Mapping[str, Any], mounted: Mapping[str, Any]) -> list[str]:
    """The servers whose registration is new, gone or different."""
    names = sorted({*current, *mounted})
    return [name for name in names if current.get(name) != mounted.get(name)]


def _served_config(registration: Any) -> dict[str, Any] | None:
    """How to reach the server, or ``None`` when it is not to be served."""
    enabled = registration is not None and registration.wanted
    return registration.child_config() if enabled else None


def _apply_registered(multiplexer: Any, mounted: Mapping[str, Any]) -> None:
    """Mount, change or unmount each server whose registration the bind changed."""
    from arbora.fleet.shared_multiplexer import apply_where_served

    current = _registered()

    async def apply_all() -> None:
        for name in _changed_names(current, mounted):
            await apply_where_served(
                multiplexer, name, _served_config(current.get(name))
            )

    asyncio.run(apply_all())


def configured_served_url() -> str:
    """The MCP URL Arbora serves at, from ``ARBORA_SERVED_MCP_URL``."""

    return str(read_env("ARBORA_SERVED_MCP_URL") or "")


def _release_recorder(fleet_start: Any) -> ReleaseRecorder:
    return getattr(fleet_start, "release_recorder", None) or ReleaseRecorder()


def _answer_waits(fleet_start: Any) -> dict[str, Any]:
    """How the onboarding waits for the servers; nothing to wait for without a start."""
    if fleet_start is None:
        return {}
    answers = fleet_start.answers
    return {"first_answer": answers.first, "later_answer": answers.later}


def _onboard_on_change(onboarder: HandshakeOnboarder) -> None:
    """Have a connector onboarded again as soon as another release of it is seen."""
    from arbora.fleet.configured_fleet import ConfiguredView

    view = registry_view()
    if not isinstance(view, ConfiguredView):
        return
    forget = view.proof_dropped

    def dropped(name: str) -> None:
        forget(name)
        onboarder.release_changed(name)

    view.proof_dropped = dropped
    view.read_soon = onboarder.read_soon


def _wake_on_late_answers(fleet_start: Any, service: FleetOnboardingService) -> None:
    if fleet_start is not None:
        fleet_start.answers.late_answer = service.wake.set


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
    engine_address: str = "",
    smoke_service: FleetSmokeService | None = None,
    spawn_worker: Callable[[tuple[str, ...]], Any] | None = None,
    feature_schema: Callable[[str], Mapping[str, Any]] | None = None,
    renew_authority: Any = None,
    after_pass: Callable[[], Awaitable[None]] | None = None,
    catalog_ready: Callable[[], bool] = lambda: True,
    fleet_start: Any = None,
) -> threading.Thread | None:
    """Start the background onboarding service; never raise into boot.

    ``engine_address`` is the engine this host serves; the supervised ingest worker
    connects to it, and without it no worker is declared.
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

    ports = compose_onboarding_ports(
        gateway,
        engine,
        session,
        engine_endpoint=engine_address,
        spawn=spawn_worker,
        feature_schema=feature_schema,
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
            release_recorder=_release_recorder(fleet_start),
            authority=renew_authority,
            bodies=multiplexer.fleet.bodies,
            handed=multiplexer.fleet.packs,
            **_answer_waits(fleet_start),
            listed_tools=lambda name: listed_digest(multiplexer.probed(name)),
        ),
        multiplexer=multiplexer,
        served_url=configured_served_url() if served_url is None else served_url,
        smoke=smoke_service,
        after_pass=after_pass,
        rebind=lambda: bind_and_apply_registry(engine, session, multiplexer),
        catalog_ready=catalog_ready,
    )
    declarations.being_read = service.in_hand.works_on
    bind_work(service.in_hand.works_on)
    _wake_on_late_answers(fleet_start, service)
    onboarder = HandshakeOnboarder(
        onboarding=service.onboarding,
        multiplexer=multiplexer,
        endpoints=service.endpoints,
        in_hand=service.in_hand,
    )
    _onboard_on_change(onboarder)
    setter = getattr(multiplexer, "set_handshake_listener", None)
    if setter is not None:
        setter(onboarder.notify)
    # Every child launch and attach passes the one release gate (ARBORA-HOST-R037.3).
    install_release_gate(service.onboarding.release_gate)
    return service.start()
