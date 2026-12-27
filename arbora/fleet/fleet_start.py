"""Shake hands with every configured server at once, off the boot path (ARBORA-FLEET-R101.30).

The start needs no engine: it reads the fleet file, asks each server what it serves and
puts the answers where the catalog reads them. A server that is slow or does not answer
holds up no other one; it is tried again with a longer limit until it answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterable
from functools import partial
from pathlib import Path
from typing import Any

from arbora.access.shipped_publications import bind_configured_servers
from arbora.api.domain.fleet.catalog_reader import forget_snapshots
from arbora.fleet.child_machines import ChildState
from arbora.fleet.configured_fleet import (
    ConfiguredView,
    configured_file,
    is_configured,
    refused_entries,
)
from arbora.fleet.evidence_first import (
    ReleaseEvent,
    ReleaseFirst,
    ReleaseState,
    install_release_first,
    known_release,
)
from arbora.fleet.first_answer_machine import AnswerEvent, AnswerState, FirstAnswers
from arbora.fleet.handed_packs import HandedPacks
from arbora.fleet.listed_servers import warn_of_unregistered
from arbora.fleet.listener_key import key_refused, take_replaced_key
from arbora.fleet.operator_file import Writer
from arbora.fleet.reachable_address import ALLOW_HOST, server_refusal
from arbora.fleet.release_proof import (
    EVIDENCE,
    failed_proof,
    fleet_faults,
    known_facts,
    proven_evidence,
)
from arbora.fleet.server_registry import install_registry_view, registry_view
from arbora.fleet.shared_multiplexer import apply_where_served
from arbora.observability.boot_phases import boot_mark
from arbora.observability.start_machine import ArboraStart, StartEvent
from arbora.security.error_surface import carry_errors

__all__ = ["FleetStart", "install_configured_fleet", "start_configured_fleet"]

logger = logging.getLogger(__name__)

#: How many handshakes run at the same time.
WIDTH = 32
#: How many servers give their lists for the comparison at the same time.
COMPARE_WIDTH = 8
#: How long the first try of one server may take, and each later one. A dead address
#: refuses at once; the limit is for a server that accepts and then says nothing.
FIRST_LIMIT_S = 10.0
LATER_LIMIT_S = 60.0
#: The waits between two tries of a server that did not answer.
PAUSE_S = 1.0
LAST_PAUSE_S = 300.0
#: The wait between two reads of the records while the engine refuses them.
RECORDS_PAUSE_S = 2.0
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
        start: ArboraStart,
        *,
        width: int = WIDTH,
        read_records: Callable[[], bool] = lambda: True,
        settle: Callable[[str], Awaitable[bool]] | None = None,
        remember: Callable[[], None] | None = None,
    ) -> None:
        self._mux = multiplexer
        #: The handshakes begin when arbora serves: the answers of a whole fleet take the
        #: interpreter from the start.
        self._start = start
        #: Where the first handshakes leave the finished packs for the onboarding.
        self.packs = HandedPacks()
        self._read_records = read_records
        self._settle = settle
        self._remember = remember
        self._slots = asyncio.Semaphore(width)
        #: Later tries wait for each other only, never a first try for them.
        self._later_slots = asyncio.Semaphore(width)
        self._stopped = asyncio.Event()
        self._ended = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        #: What each server said so far; the onboarding waits for it.
        self.answers = FirstAnswers()
        #: The servers whose pack arbora holds; they show their release first.
        self.release_first = ReleaseFirst(known_release)
        self._compare_slots = asyncio.Semaphore(COMPARE_WIDTH)
        #: Set once every server had its first try; the comparisons wait for that.
        self._all_tried = asyncio.Event()
        self._tries: asyncio.TaskGroup | None = None
        #: Servers whose name led inside and leads out again, until they are up.
        self._reopening: set[str] = set()
        #: Holds the releases this start has checked, for the pass that records them.
        self.release_recorder: Any = None

    def stop(self) -> None:
        """End the handshakes; safe from another thread."""
        self._start.stop()
        self._ended.set()
        self._wake_tries()

    def _wake_tries(self) -> None:
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stopped.set)

    async def _settled(self, name: str) -> None:
        """What follows once the server is served, such as the proof of its release."""
        if self.release_first.is_unproven(name):
            await self._proves_first(name)
        else:
            await self._settles(name)

    async def _settles(self, name: str) -> None:
        """Prove a server that told its lists.

        After the last pause the onboarding passes go on trying.
        """
        tried = iter(SETTLE_PAUSES_S)
        done = await self._settles_after(name, next(tried))
        # Whether or not the check passed: the server has answered.
        self.answers.fire(name, AnswerEvent.ANSWER)
        for pause_s in tried:
            if done:
                return
            done = await self._settles_after(name, pause_s)

    async def _proves_first(self, name: str) -> None:
        """Prove a server that showed its release only; its lists are compared later.

        A proof that cannot be made yet holds nobody up: the server tells everything now.
        """
        await self._try_to_settle(name)
        if failed_proof(name):
            self.release_first.fire(name, ReleaseEvent.REFUSE)
            self.answers.fire(name, AnswerEvent.ANSWER)
        elif proven_evidence(name):
            self.release_first.fire(name, ReleaseEvent.PROVEN)
            self._go_on(self._compared(name))
        else:
            self.release_first.fire(name, ReleaseEvent.OTHER)
            await self._asks_in_full(name)

    async def _asks_in_full(self, name: str) -> None:
        if await self._answers(name, FIRST_LIMIT_S, self._later_slots):
            await self._settles(name)
        else:
            self._go_on(self._again(name))

    def _go_on(self, work: Coroutine[Any, Any, None]) -> None:
        assert self._tries is not None  # nosec B101 - only while the start runs
        self._tries.create_task(work)

    async def _compared(self, name: str) -> None:
        """Have a proven server tell its lists; the onboarding compares them (R041.29)."""
        await self._all_tried.wait()
        pause_s = PAUSE_S
        while self._may_try(name):
            self.release_first.fire(name, ReleaseEvent.COMPARE)
            evidence = await self._tells_its_lists(name)
            if evidence is not None:
                await self._hand_over(name, evidence)
                return
            self.release_first.fire(name, ReleaseEvent.NO_ANSWER)
            self.answers.move(name, AnswerEvent.NO_ANSWER, AnswerState.ASKING)
            if await self._stops_within(pause_s):
                return
            pause_s = min(pause_s * 2, LAST_PAUSE_S)
        self._leaves(name)

    async def _tells_its_lists(self, name: str) -> str | None:
        """The release that came with the lists; ``None`` when the server is silent."""
        self.packs.want_of(name)
        async with self._compare_slots:
            info = await self._mux.probe_server(name, timeout=LATER_LIMIT_S)
        if not info.get("error"):
            return str(info.get(EVIDENCE) or "")
        # The proof still counts; a kept failure would take it from the tools.
        self._mux.probe.keep_release(name, proven_evidence(name))
        return None

    async def _hand_over(self, name: str, evidence: str) -> None:
        """The pass compares now; a server that changed its release is proven again."""
        if evidence and evidence == proven_evidence(name):
            self.answers.fire(name, AnswerEvent.ANSWER)
            return
        self.release_first.fire(name, ReleaseEvent.OTHER)
        await self._settled(name)

    def _leaves(self, name: str) -> None:
        """The server is not asked any more: arbora stops, or no longer serves it."""
        if self._stopped.is_set():
            self.answers.move(name, AnswerEvent.STOP, AnswerState.SILENT)
            return
        self.release_first.leave(name)
        self.answers.move(name, AnswerEvent.NO_ANSWER, AnswerState.ASKING)
        self.answers.move(name, AnswerEvent.LEAVE, AnswerState.SILENT)

    async def _settles_after(self, name: str, pause_s: float) -> bool:
        """Whether nothing is left to try for a served server, after a pause."""
        return await self._stops_within(pause_s) or await self._try_to_settle(name)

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
            self._reopening.discard(name)
            return False
        return await self._answers(name, limit_s, slots)

    async def _answers(
        self, name: str, limit_s: float, slots: asyncio.Semaphore
    ) -> bool:
        # A kept failure would be returned instead of a new try.
        self._mux._probe_cache.pop(name, None)
        async with self._turn(name, slots):
            ask = {True: self._shows_its_release, False: self._tells_all}
            return await ask[self.release_first.is_unproven(name)](name, limit_s)

    @contextlib.asynccontextmanager
    async def _turn(self, name: str, slots: asyncio.Semaphore) -> AsyncIterator[None]:
        """A place; none is needed for a server that a call waits for."""
        place = asyncio.ensure_future(slots.acquire())
        wanted = asyncio.ensure_future(self.release_first.wanted(name))
        try:
            await asyncio.wait({place, wanted}, return_when=asyncio.FIRST_COMPLETED)
            yield
        finally:
            wanted.cancel()
            if not place.cancel():
                slots.release()

    async def _tells_all(self, name: str, limit_s: float) -> bool:
        info = await self._mux.probe_server(name, timeout=limit_s)
        return not info.get("error")

    async def _shows_its_release(self, name: str, limit_s: float) -> bool:
        """Ask for the release only; one that arbora does not know is asked for all."""
        evidence = await self._mux.probe.read_release(name, limit_s)
        if evidence is None:
            return False
        if self.release_first.is_known(name, evidence):
            self._mux.probe.keep_release(name, evidence)
            return True
        self.release_first.fire(name, ReleaseEvent.OTHER)
        return await self._tells_all(name, limit_s)

    def _may_try(self, name: str) -> bool:
        """Whether the server is still served and a new try can end otherwise."""
        return name in self._mux.load_catalog() and not self._stays_shut(name)

    def _stays_shut(self, name: str) -> bool:
        return _needs_a_person(name) and name not in self._reopening

    async def _again(self, name: str) -> None:
        """Go on with a server that did not answer its first try."""
        self.release_first.move(name, ReleaseEvent.NO_ANSWER, ReleaseState.PROVING)
        self.answers.move(name, AnswerEvent.NO_ANSWER, AnswerState.ASKING)
        await self._until_it_answers(name)

    async def _comes_back(self, name: str) -> None:
        """Ask a server again whose refused key was replaced, or whose name leads out."""
        if self.answers.state(name) is AnswerState.GONE:
            self.answers.fire(name, AnswerEvent.RETURN)
            self.release_first.move(name, ReleaseEvent.RETURN, ReleaseState.GONE)
            await self._until_it_answers(name)
        await self._is_reopened(name)

    async def _is_reopened(self, name: str) -> None:
        """Forget that the name led inside, once the server is up.

        Only this step forgets it. Where the server does not come up, the next look at the
        name tries it again.
        """
        while name in self._reopening and self._is_connecting(name):
            if await self._stops_within(PAUSE_S):
                return
        if name in self._reopening and self._is_up(name):
            view: Any = registry_view()
            view.leads_inside.pop(name, None)
        self._reopening.discard(name)

    def _is_connecting(self, name: str) -> bool:
        child = self._mux.children.get(name)
        return child is not None and child.state is ChildState.RESTARTING

    def _is_up(self, name: str) -> bool:
        """Whether it answered, and a connection that is mounted runs again."""
        child = self._mux.children.get(name)
        runs = child is None or child.state is ChildState.UP
        return runs and self.answers.state(name) is not AnswerState.GONE

    async def _until_it_answers(self, name: str) -> None:
        """Try one server until it answers, is no longer served, or arbora stops."""
        pause_s = PAUSE_S
        while not await self._stops_within(pause_s) and self._may_try(name):
            if await self._reached_later(name):
                logger.info("the configured server %s answered", name)
                await self._settled(name)
                return
            pause_s = min(pause_s * 2, LAST_PAUSE_S)
        self._leaves(name)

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
                tries.create_task(self._comes_back(name))

    async def _opened(self, view: Any) -> list[str]:
        """The servers whose key was replaced, or whose name leads to an open address."""
        if not view:
            return []
        closed = filter(key_refused, tuple(view.listener_keys))
        opened = [name for name in closed if await self._new_key_for(name)]
        for name in set(view.leads_inside) - self._reopening:
            if await self._leads_out(name):
                self._reopening.add(name)
                await _begin_again(view, name)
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
        await _begin_again(registry_view(), name)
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
        self.release_first.expect(names)
        install_release_first(self.release_first)
        self.answers.expect(names)
        self.packs.wanted = True
        async with asyncio.TaskGroup() as tries:
            self._tries = tries

            async def serve(name: str) -> str | None:
                missing = await self._first(name)
                later = self._again if missing else self._settled
                tries.create_task(later(name))
                return missing

            tries.create_task(self._keep_records())
            tries.create_task(self._watch_keys(tries))
            asked = [tries.create_task(serve(name)) for name in names]
            left = [name for name in await asyncio.gather(*asked) if name]
            self.packs.wanted = False
            self._all_tried.set()
            self._start.tell(StartEvent.ASKED_FLEET)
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
        return self._start.tell(StartEvent.READ_RECORDS)

    def _may_ask(self) -> bool:
        """Wait for the records and until arbora serves; ``False`` when it stops before."""
        read = self._wait_for_records()
        return read and self._start.wait_until_fleet_may_be_asked()

    def _serve_recorded(self) -> None:
        if self._may_ask():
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
                self.answers.stop()
                self.release_first.stop()

        threading.Thread(
            target=carry_errors(run), name="fleet-start", daemon=True
        ).start()


async def _begin_again(view: Any, name: str) -> None:
    """A mounted connector that had failed gets one more restart budget."""
    if isinstance(view, ConfiguredView):
        begun = view.try_again(name)
        if begun is not None:
            await begun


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


class FleetFileMissing(RuntimeError):
    """The operator named a fleet file that arbora can not read, so it does not start."""


def _fleet_file() -> Path:
    """The fleet file; one that the operator named must be readable."""
    from arbora.core.settings import fleet_file_is_named, mcp_config_path

    path = mcp_config_path()
    if fleet_file_is_named() and not os.access(path, os.R_OK):
        raise FleetFileMissing(
            f"ARBORA_MCP_CONFIG_FILE names {path}, but arbora can not read this file. "
            "Put the file there, or remove the setting to start without it."
        )
    return path


def install_configured_fleet(multiplexer: Any) -> ConfiguredView:
    """Make the fleet file the registry view and the running catalog, with no engine."""
    path = _fleet_file()
    fault, refused = "", {}
    hosts = multiplexer.fleet.config.mcp_http_allowed_private_hosts
    try:
        configured, writer = configured_file(path, hosts)
        refused = refused_entries(path, hosts)
    except (OSError, ValueError) as exc:
        logger.error("the fleet file is not readable: %s", exc, exc_info=True)
        configured, writer, fault = {}, Writer.OTHERS, type(exc).__name__
    view = ConfiguredView(configured, refused, writer=writer)
    if fault:
        view.faults["fleet_file"] = fault
    view.private_hosts = tuple(multiplexer.fleet.config.mcp_http_allowed_private_hosts)
    view.declarations = getattr(multiplexer.fleet, "declarations", None)
    install_registry_view(view)
    _name_refused_addresses()
    bind_configured_servers(is_configured)
    multiplexer.install_registered()
    return view


def _bind_leave(multiplexer: Any) -> None:
    """How a connector whose proof failed or is lost leaves what is served."""
    from arbora.api.invoke.changed_connector import bind_release_question
    from arbora.fleet.release_proof import learned_by_asking

    view = registry_view()
    if isinstance(view, ConfiguredView):
        view.leave = partial(apply_where_served, multiplexer, config=None)
        view.proof_dropped = partial(_forget_what_it_said, multiplexer)
        view.ask_again = partial(multiplexer.probe_server, force=True)
        bind_release_question(learned_by_asking)


def _forget_what_it_said(multiplexer: Any, name: str) -> None:
    """The list and the pack of the release before; both are read again when needed."""
    multiplexer._probe_cache.pop(name, None)
    forget_snapshots(getattr(multiplexer, "_fleet_catalog_reader", None))


def start_configured_fleet(
    multiplexer: Any,
    engine: Any,
    session: Any,
    *,
    action_policies: Any,
    arbora_start: ArboraStart,
    payment_servers: Iterable[str] = (),
) -> FleetStart:
    """Read the records, then shake hands with every server; all of it on a thread.

    The handshakes begin when ``arbora_start`` serves.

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
            read = bind_and_apply_registry(engine, session, multiplexer)
        warn_of_unregistered(payment_servers)
        return read

    async def settle(name: str) -> bool:
        with use_actor(session.actor), use_session(session):
            return await settle_server(multiplexer, name)

    def remember() -> None:
        admin = server_admin()
        if admin is not None:
            with use_actor(session.actor), use_session(session):
                admin.remember_packs()

    start = FleetStart(
        multiplexer,
        arbora_start,
        read_records=read_records,
        settle=settle,
        remember=remember,
    )
    start.release_recorder = onboarding.release_recorder
    start.packs = multiplexer.fleet.packs
    start.start()
    return start


async def settle_server(multiplexer: Any, name: str) -> bool:
    """Prove the release of a served connector, or record an outside server's texts."""
    from arbora.fleet.release_gate import installed_gate
    from arbora.fleet.release_proof import note_check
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

    from arbora.fleet.release_proof import prove

    try:
        await prove(gate, name, evidence)
    except ReleaseVerificationError as refusal:
        logger.warning("the release of %s is not proven: %s", name, refusal.code)
        return bool(failed_proof(name))
    return True
