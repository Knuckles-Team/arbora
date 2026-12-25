"""Shake hands with every configured server at once, off the boot path (ARBORA-FLEET-R101.30).

The start needs no engine: it reads the fleet file, asks each server what it serves and
puts the answers where the catalog reads them. A server that is slow or does not answer
holds up no other one; it is tried again with a longer limit until it answers.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from functools import partial
from typing import Any

from arbora.access.shipped_publications import bind_configured_servers
from arbora.api.domain.fleet.catalog_reader import forget_snapshots
from arbora.fleet.configured_fleet import (
    ConfiguredView,
    configured_registrations,
    is_configured,
)
from arbora.fleet.listener_key import key_refused, take_replaced_key
from arbora.fleet.reachable_address import ALLOW_HOST, server_refusal
from arbora.fleet.release_proof import fleet_faults, known_facts
from arbora.fleet.server_registry import install_registry_view, registry_view
from arbora.observability.boot_phases import boot_mark
from arbora.security.error_surface import carry_errors

__all__ = ["FleetStart", "install_configured_fleet", "start_configured_fleet"]

logger = logging.getLogger(__name__)

#: How many handshakes run at the same time.
WIDTH = 32
#: How long the first try of one server may take, and each later one. A dead address
#: refuses at once; the limit is for a server that accepts and then says nothing.
FIRST_LIMIT_S = 10.0
LATER_LIMIT_S = 60.0
#: The waits between two tries of a server that did not answer.
PAUSE_S = 1.0
LAST_PAUSE_S = 300.0
#: The wait between two reads of the records while the engine refuses them.
RECORDS_PAUSE_S = 2.0
#: The wait of an onboarding pass for the names of the servers that are asked.
LISTED_PAUSE_S = 0.05
#: How often the setting of a refused listener key is read again.
KEY_PAUSE_S = 60.0
#: How often what the packs say is compared with the records; equal ones cost nothing.
REMEMBER_PAUSE_S = 5.0
#: The waits before each try of what follows a served server.
SETTLE_PAUSES_S = (0.0, 1.0, 2.0, 5.0, 15.0, 60.0)


class FleetStart:
    """The handshakes of one start: every server on its own, a bounded number at once.

    ``read_records`` reads what was changed at run time and answers whether that
    worked. No server is contacted before it did, because a server that somebody
    switched off must stay alone. ``settle`` runs for each server after it is served.
    """

    def __init__(
        self,
        multiplexer: Any,
        *,
        width: int = WIDTH,
        read_records: Callable[[], bool] = lambda: True,
        settle: Callable[[str], Awaitable[bool]] | None = None,
        remember: Callable[[], None] | None = None,
    ) -> None:
        self._mux = multiplexer
        self._read_records = read_records
        self._settle = settle
        self._remember = remember
        self._slots = asyncio.Semaphore(width)
        #: Later tries wait for each other only, never a first try for them.
        self._later_slots = asyncio.Semaphore(width)
        self._stopped = asyncio.Event()
        self._ended = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        #: Per server whether it answered its first handshake; set after its proof.
        self._firsts: dict[str, Future[bool]] = {}
        self._listed = threading.Event()
        #: Called when a server answers that did not at first.
        self.late_answer: Callable[[], None] = lambda: None
        #: Holds the releases this start has checked, for the pass that records them.
        self.release_recorder: Any = None

    async def first_answer(self, name: str) -> bool:
        """Whether this server answered at first; waits until that is known.

        Safe on any thread. A server that this start does not ask counts as answering.
        """
        while not self._listed.is_set():
            await asyncio.sleep(LISTED_PAUSE_S)
        first = self._firsts.get(name)
        return first is None or await asyncio.shield(asyncio.wrap_future(first))

    def _expect(self, names: list[str]) -> None:
        self._firsts = {name: Future() for name in names}
        self._listed.set()

    def _release_waiting(self) -> None:
        self._listed.set()
        for name in list(self._firsts):
            self._told(name, False)

    def _told(self, name: str, answered: bool) -> None:
        first = self._firsts.get(name)
        if first is not None and not first.done():
            first.set_result(answered)

    def stop(self) -> None:
        """End the handshakes; safe from another thread."""
        self._ended.set()
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stopped.set)

    async def _settled(self, name: str) -> None:
        """What follows once the server is served, such as the proof of its release.

        After the last pause the onboarding passes go on trying.
        """
        for pause_s in SETTLE_PAUSES_S:
            done = await self._stops_within(pause_s) or await self._try_to_settle(name)
            self._told(name, True)
            if done:
                return

    async def _try_to_settle(self, name: str) -> bool:
        try:
            return self._settle is None or await self._settle(name)
        except Exception:  # the server is served; only this step is missing
            logger.warning("%s is served; a later step failed", name, exc_info=True)
            return False

    async def _is_reached(
        self, name: str, limit_s: float, slots: asyncio.Semaphore
    ) -> bool:
        """Whether the server answers at an address that arbora may reach."""
        if await _leads_inside(name, limit_s):
            return False
        return await self._answers(name, limit_s, slots)

    async def _answers(
        self, name: str, limit_s: float, slots: asyncio.Semaphore
    ) -> bool:
        # A kept failure would be returned instead of a new try.
        self._mux._probe_cache.pop(name, None)
        async with slots:
            info = await self._mux.probe_server(name, timeout=limit_s)
        return not info.get("error")

    def _may_try(self, name: str) -> bool:
        """Whether the server is still served and a new try can end otherwise."""
        return name in self._mux.load_catalog() and not _needs_a_person(name)

    async def _again(self, name: str) -> None:
        """Try one server until it answers, is no longer served, or arbora stops."""
        self._told(name, False)
        pause_s = PAUSE_S
        while not await self._stops_within(pause_s) and self._may_try(name):
            if await self._reached_later(name):
                logger.info("the configured server %s answered", name)
                self._firsts[name] = Future()  # known again after the proof
                self.late_answer()
                await self._settled(name)
                return
            pause_s = min(pause_s * 2, LAST_PAUSE_S)
        self._firsts.pop(name, None)  # not asked any more

    async def _reached_later(self, name: str) -> bool:
        """A later try; a failure of one server never ends the tries of the others."""
        try:
            return await self._is_reached(name, LATER_LIMIT_S, self._later_slots)
        except Exception:
            logger.warning("a later handshake with %s failed", name, exc_info=True)
            return False

    async def _stops_within(self, seconds: float) -> bool:
        try:
            await asyncio.wait_for(self._stopped.wait(), seconds)
        except TimeoutError:
            return False
        return True

    async def _keep_records(self) -> None:
        """Record what the packs of the proven connectors say, until arbora stops."""
        while self._remember and not await self._stops_within(REMEMBER_PAUSE_S):
            try:
                await asyncio.to_thread(self._remember)
            except Exception:  # tried again after the next pause
                logger.warning("a pack's effects are not recorded", exc_info=True)

    async def _watch_keys(self, tries: asyncio.TaskGroup) -> None:
        """Ask a server again whose refused listener key was replaced, once for each key,
        and one whose name does not lead to a private address any more."""
        # A start that keeps no records ends after its handshakes.
        while self._remember and not await self._stops_within(KEY_PAUSE_S):
            for name in await self._opened(registry_view()):
                tries.create_task(self._again(name))

    async def _opened(self, view: Any) -> list[str]:
        """The servers whose key was replaced, or whose name leads to an open address."""
        if not view:
            return []
        closed = filter(key_refused, tuple(view.listener_keys))
        opened = [name for name in closed if await self._new_key_for(name)]
        for name in tuple(view.leads_inside):
            if await self._leads_out(name):
                _try_again(view, name)
                opened.append(name)
        return opened

    async def _leads_out(self, name: str) -> bool:
        try:
            return not await _leads_inside(name, FIRST_LIMIT_S)
        except Exception:  # the other servers are asked all the same
            logger.warning("the address of %s is not judged", name, exc_info=True)
            return False

    async def _new_key_for(self, name: str) -> bool:
        config = self._mux.fleet.config
        if not await asyncio.to_thread(take_replaced_key, name, config):
            return False
        logger.info("%s: the listener key was replaced", name)
        _try_again(registry_view(), name)
        return True

    async def _first(self, name: str) -> str | None:
        """The first try; the name when a later one is needed."""
        try:
            answered = await self._is_reached(name, FIRST_LIMIT_S, self._slots)
            return None if answered else name
        except Exception:  # one server never ends the start of the others
            logger.warning("the handshake with %s failed", name, exc_info=True)
            return name

    async def run(self) -> None:
        """Ask every configured server at once; then only those that did not answer."""
        self._loop = asyncio.get_running_loop()
        names, began = list(self._mux.load_catalog()), time.monotonic()
        self._expect(names)
        async with asyncio.TaskGroup() as tries:

            async def serve(name: str) -> str | None:
                missing = await self._first(name)
                later = self._again if missing else self._settled
                tries.create_task(later(name))
                return missing

            tries.create_task(self._keep_records())
            tries.create_task(self._watch_keys(tries))
            asked = [tries.create_task(serve(name)) for name in names]
            left = [name for name in await asyncio.gather(*asked) if name]
            boot_mark("fleet_asked")
            logger.log(
                logging.WARNING if left else logging.INFO,
                "%d of %d configured servers answered after %.1f s; tried again: %s",
                len(names) - len(left),
                len(names),
                time.monotonic() - began,
                ", ".join(left) or "none",
            )

    def _wait_for_records(self) -> bool:
        """Read the records until that works; ``False`` when arbora stops before."""
        while not self._read_records():
            logger.error("no server is contacted: the server records are not readable")
            if self._ended.wait(RECORDS_PAUSE_S):
                return False
        return True

    def _serve_recorded(self) -> None:
        if self._wait_for_records():
            asyncio.run(self._run_scoped())

    async def _run_scoped(self) -> None:
        from arbora.epistemic import temporary_client_scope

        async with temporary_client_scope():
            await self.run()

    def start(self) -> None:
        def run() -> None:
            try:
                self._serve_recorded()
            except Exception:  # serving outlives the start
                logger.exception("the handshakes of the configured servers stopped")
            finally:  # nobody waits for a start that has ended
                self._release_waiting()

        threading.Thread(
            target=carry_errors(run), name="fleet-start", daemon=True
        ).start()


def _try_again(view: Any, name: str) -> None:
    """A mounted connector that had failed gets one more restart budget."""
    if isinstance(view, ConfiguredView):
        view.try_again(name)


def _needs_a_person(name: str) -> bool:
    return key_refused(name) or bool(known_facts(name).address)


async def _leads_inside(name: str, limit_s: float) -> bool:
    """Whether arbora may not reach the server by what its name resolves to now.

    A name service that does not answer in time is no refusal; the connection says so.
    """
    known = bool(known_facts(name).address)
    try:
        async with asyncio.timeout(limit_s):
            refused = bool(await server_refusal(name))
    except TimeoutError:
        return known
    if refused and not known:
        _name_refused_addresses()
    return refused


def _name_refused_addresses() -> None:
    """One line for the operator; the status of each server says the same."""
    names = fleet_faults().get("address_refused")
    if names:
        logger.error("arbora may not reach these servers: %s; %s", names, ALLOW_HOST)


def install_configured_fleet(multiplexer: Any) -> ConfiguredView:
    """Make the fleet file the registry view and the running catalog, with no engine."""
    from arbora.core.settings import mcp_config_path

    fault = ""
    try:
        configured = configured_registrations(
            mcp_config_path(), multiplexer.fleet.config.mcp_http_allowed_private_hosts
        )
    except (OSError, ValueError) as exc:
        logger.error("the fleet file is not readable: %s", exc, exc_info=True)
        configured, fault = {}, type(exc).__name__
    view = ConfiguredView(configured)
    if fault:
        view.faults["fleet_file"] = fault
    view.private_hosts = tuple(multiplexer.fleet.config.mcp_http_allowed_private_hosts)
    install_registry_view(view)
    _name_refused_addresses()
    bind_configured_servers(is_configured)
    multiplexer.install_registered()
    return view


def _bind_leave(multiplexer: Any) -> None:
    """How a connector whose proof failed or is lost leaves what is served."""
    view = registry_view()
    if isinstance(view, ConfiguredView):
        view.leave = partial(multiplexer.apply_registration, config=None)
        view.proof_dropped = partial(
            forget_snapshots, getattr(multiplexer, "_fleet_catalog_reader", None)
        )


def start_configured_fleet(
    multiplexer: Any, engine: Any, session: Any, *, action_policies: Any
) -> FleetStart:
    """Read the records, then shake hands with every server; all of it on a thread.

    The release gate is there from the first handshake, so a proof needs no wait for
    the onboarding service.
    """
    from arbora.fleet.onboarding import FleetOnboarding
    from arbora.fleet.onboarding_service import bind_and_apply_registry
    from arbora.fleet.release_gate import install_release_gate
    from arbora.fleet.release_record import ReleaseRecorder
    from arbora.fleet.server_admin import server_admin
    from arbora.security.actor_context import use_actor
    from arbora.security.session import use_session

    onboarding = FleetOnboarding(
        engine=engine,
        session=session,
        declarations=multiplexer.fleet.declarations,
        action_policies=action_policies,
        release_recorder=ReleaseRecorder(),
    )
    install_release_gate(onboarding.release_gate)
    _bind_leave(multiplexer)

    def read_records() -> bool:
        with use_actor(session.actor), use_session(session):
            return bind_and_apply_registry(engine, session, multiplexer)

    async def settle(name: str) -> bool:
        with use_actor(session.actor), use_session(session):
            return await settle_server(multiplexer, name)

    def remember() -> None:
        admin = server_admin()
        if admin is not None:
            with use_actor(session.actor), use_session(session):
                admin.remember_packs()

    start = FleetStart(
        multiplexer, read_records=read_records, settle=settle, remember=remember
    )
    start.release_recorder = onboarding.release_recorder
    start.start()
    return start


async def settle_server(multiplexer: Any, name: str) -> bool:
    """Prove the release of a served connector, or record an outside server's texts."""
    from arbora.fleet.release_gate import installed_gate
    from arbora.fleet.release_proof import EVIDENCE, note_check
    from arbora.fleet.server_class import policy_for

    if not policy_for(name).sends_arbora_credentials:
        return await _record_first_sight()
    gate = installed_gate()
    evidence = str(multiplexer._probe_cache.get(name, {}).get(EVIDENCE) or "")
    if gate is None or not evidence:
        note_check(name, 0.0, "RELEASE_GATE_MISSING" if evidence else "NO_EVIDENCE")
        return not evidence
    return await _prove_release(gate, name, evidence)


async def _record_first_sight() -> bool:
    from arbora.fleet.server_admin import server_admin

    admin = server_admin()
    if admin is not None:
        await asyncio.to_thread(admin.remember_first_sight)
    return admin is not None


async def _prove_release(gate: Any, name: str, evidence: str) -> bool:
    """Prove one release; ``False`` when a later try can still succeed."""
    from scion_sdk.runner.errors import ReleaseVerificationError

    from arbora.fleet.release_proof import failed_proof, prove

    try:
        await prove(gate, name, evidence)
    except ReleaseVerificationError as refusal:
        logger.warning("the release of %s is not proven: %s", name, refusal.code)
        return bool(failed_proof(name))
    return True
