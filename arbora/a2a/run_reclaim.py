"""The end of A2A runs that a restart cut off (ARBORA-A2A-R001.2.2.4).

A host that dies mid-run leaves a WorkItem whose lease then passes, or one that no
worker ever claimed. This consumer finds such an item, claims it by name and ends the
run as failed with the reason ``RUN_INTERRUPTED``: no step is repeated and no run stays
active for good. It holds no state that correctness depends on: the item, its lease
fence, the delegation and the event log live in the engine.

A run that waits for the word of its person is left alone until its questions are decided.
Then it goes on from its checkpoint (ARBORA-PTE-R005.1).

``resumes`` lets it take the run up again from its checkpoint instead
(ARBORA-A2A-R001.2.2). The served host does not set it before the limits of a run live in
the engine (ARBORA-A2A-R034), because a resumed run would get its budget anew.

The engine refuses the named claim with ``DELEGATION_INVALID`` when the delegation
is revoked, expired or no longer held, and it does not fail the item. The consumer
finishes it: a final ``failed`` event goes through the event log first, then
``CancelWorkItem`` makes the item terminal, so a stream delivers ``failed`` only
once the item is terminal (``ARBORA-A2A-R001.4.1``). All time comes from the
injected clock and waiting from the injected ``sleep``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from arbora import work_items
from arbora.core.run_end import CANCELLED
from arbora.security.session import use_session

from .event_log import FAILURE_KEY
from .run_delegation import (
    DELEGATION_INVALID,
    RunDelegationRefused,
    claim_refused,
    delegation_refused,
)
from .run_take_up import end_of_left
from .run_waits import all_decided
from .run_worker import INTERRUPTED, held_claim

__all__ = [
    "A2ARunReclaimConsumer",
    "A2ARunReclaimService",
    "ExpiredLeaseCandidates",
    "ReclaimCandidate",
    "ReclaimOutcome",
    "build_run_reclaim_service",
]

_KIND = "orchestrator_task"
_SCHEMA = "arbora-a2a-unary-v1"
_PREFIX = "workitem:orchestrator:"
_HELD = frozenset({"leased", "running"})
#: The states of an item that no worker holds and that has not ended.
_WAITING = frozenset({"submitted", "ready"})
_PAGE = 100
#: No end: the questions of the run are decided, and it goes on from its checkpoint.
_DECIDED = "decided"
_GOES_ON = (frozenset({_DECIDED}), frozenset({_DECIDED, INTERRUPTED}))
DEFAULT_POLL_INTERVAL_S = 2.0
_POLL_RANGE = (0.1, 60.0)


@dataclass(frozen=True, slots=True)
class ReclaimCandidate:
    """One expired-lease item and the verified session of its tenant and owner."""

    session: Any
    item: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ReclaimOutcome:
    item_id: str
    #: ``interrupted``, ``resumed``, ``failed`` (the delegation was refused), ``left``
    #: (it is paused) or ``skipped``.
    outcome: str


class ExpiredLeaseCandidates:
    """The A2A items of each tenant that no worker holds any more on the injected clock."""

    def __init__(
        self,
        work_engine_provider: Callable[[], Any],
        sessions: Callable[[], Iterable[Any]],
        *,
        clock: Callable[[], float],
        hold_s: float = work_items.RUN_HOLD_SECONDS,
    ) -> None:
        self._engine = work_engine_provider
        self._sessions = sessions
        self._hold_s = hold_s
        self._clock = clock

    def __call__(self) -> list[ReclaimCandidate]:
        now_ms = int(self._clock() * 1000)
        found: list[ReclaimCandidate] = []
        for session in self._sessions():
            with use_session(session):
                cursor: str | None = None
                while True:
                    page = work_items.list_work_items(
                        self._engine(), kind=_KIND, cursor=cursor, limit=_PAGE
                    )
                    for item in page.get("items", ()):
                        if self.expired(item, now_ms):
                            found.append(ReclaimCandidate(session, item))
                    cursor = page.get("next_cursor")
                    if not cursor:
                        break
        return found

    def expired(self, item: Mapping[str, Any], now_ms: int) -> bool:
        """An A2A item whose lease has passed, or that nobody claimed for as long."""
        metadata = item.get("metadata")
        until = _free_from(item, self._hold_s)
        return (
            isinstance(metadata, Mapping)
            and metadata.get("a2a_schema") == _SCHEMA
            and isinstance(until, int)
            and until <= now_ms
        )


def _person_of(item: Mapping[str, Any]) -> str:
    return str((item.get("submitter") or {}).get("principal") or "")


def _free_from(item: Mapping[str, Any], hold_s: float) -> Any:
    """When no worker holds an unfinished item any more, in milliseconds; else ``None``."""
    if item.get("status") in _HELD:
        return item.get("lease_expires_at_ms")
    since = item.get("updated_at_ms")
    if item.get("status") not in _WAITING or not isinstance(since, int):
        return None
    # Its host claims a run at once after it was accepted.
    return since + int(hold_s * 1000)


@contextlib.contextmanager
def _refusals_of(worker: Any) -> Iterator[None]:
    """Name why the person may not go on, when the engine refuses the delegation.

    The worker asked for the person before the claim and knows more than the engine says.
    """
    try:
        yield
    except Exception as exc:  # only the delegation refusal is an answer
        if not delegation_refused(exc):
            raise
        raise claim_refused(getattr(worker, "refused", None)) from exc


class A2ARunReclaimConsumer:
    """Claim and end the A2A runs that a dead host left behind."""

    def __init__(
        self,
        *,
        authority: Any,
        candidates: Callable[[], Iterable[ReclaimCandidate]],
        clock: Callable[[], float],
        work_engine_provider: Callable[[], Any],
        sleep: Callable[[float], Any] = asyncio.sleep,
        emit: Callable[[str, Mapping[str, Any]], None] | None = None,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        lease_ttl_s: float = work_items.RUN_HOLD_SECONDS,
        resumes: bool = False,
    ) -> None:
        low, high = _POLL_RANGE
        if not low <= poll_interval_s <= high:
            raise ValueError(f"poll_interval_s must be within [{low}, {high}]")
        self._authority = authority
        self._candidates = candidates
        self._clock = clock
        self._engine = work_engine_provider
        self._sleep = sleep
        self._emit = emit or (lambda _event, _fields: None)
        self._poll = poll_interval_s
        self._lease_ttl_s = lease_ttl_s
        #: Why a run goes on from its checkpoint instead of its end.
        self._goes_on = _GOES_ON[resumes]
        self._task: asyncio.Task[None] | None = None

    async def reclaim(self, candidate: ReclaimCandidate) -> ReclaimOutcome:
        """Claim one item by name and end or resume it; fail it on a refused delegation."""
        item = candidate.item
        item_id = str(item["work_item_id"])
        engine = self._engine()
        with use_session(candidate.session):
            why = await self._why(engine, candidate)
            if why is None:
                return ReclaimOutcome(item_id, "left")
            try:
                claim = await self._claim(engine, item_id, candidate)
            except RunDelegationRefused as refused:
                await self._fail(engine, item, refused.why)
                self._emit("a2a_run_delegation_refused", {"work_item_id": item_id})
                return ReclaimOutcome(item_id, "failed")
            if claim is None:
                return ReclaimOutcome(item_id, "skipped")
            return await self._end_or_resume(engine, candidate, claim, why)

    async def _end_or_resume(
        self, engine: Any, candidate: ReclaimCandidate, claim: Any, why: str
    ) -> ReclaimOutcome:
        item, session = candidate.item, candidate.session
        if why in self._goes_on:
            return await self._resume(engine, item, claim, session)
        item_id = str(item["work_item_id"])
        reason = await self._authority.end_interrupted(
            engine, item, claim, session=session, why=why
        )
        self._emit("a2a_run_interrupted", {"work_item_id": item_id, "reason": reason})
        return ReclaimOutcome(item_id, "interrupted")

    async def _why(self, engine: Any, candidate: ReclaimCandidate) -> str | None:
        """Why the run is taken up: its end, or that its person decided."""
        end = await self._end_of(engine, candidate)
        goes_on = end is None and await self._may_go_on(candidate)
        return _DECIDED if goes_on else end

    async def _end_of(self, engine: Any, candidate: ReclaimCandidate) -> str | None:
        """Why the run ends; ``None`` while it is paused or waits for its person."""
        item, session = candidate.item, candidate.session
        first_of = partial(self._authority._admitted_item, engine, session)
        pauses, now_ms = self._authority.runs._pauses, int(self._clock() * 1000)
        hold_ms = int(self._lease_ttl_s * 1000)
        why = await asyncio.to_thread(
            end_of_left, item, first_of, pauses.too_long, now_ms, hold_ms
        )
        since = work_items.paused_at(item)
        if why is not None or (since is None and not work_items.waits_of(item)):
            return why
        person = _person_of(item)
        if await pauses.stopped_for(str(session.tenant), person):
            return CANCELLED
        if since is None:
            return None
        run_id = work_items.run_id_of(item)
        await pauses.remind(person, run_id, str(item["work_item_id"]), since)
        return None

    async def _may_go_on(self, candidate: ReclaimCandidate) -> bool:
        """Whether the run only waited for its person, and every question is decided."""
        item = candidate.item
        if not work_items.waits_of(item) or work_items.paused_at(item) is not None:
            return False
        person, tenant = _person_of(item), str(candidate.session.tenant)
        return await all_decided(self._authority.questions, tenant, person, item)

    async def _resume(
        self, engine: Any, item: Mapping[str, Any], claim: Any, session: Any
    ) -> ReclaimOutcome:
        item_id = str(item["work_item_id"])
        try:
            await self._authority.resume_reclaimed(
                engine,
                dict(item),
                claim,
                session=session,
            )
        except RunDelegationRefused as refused:
            # The claim names no delegation of the run's owner: no step runs.
            await self._fail(engine, item, DELEGATION_INVALID)
            self._emit(
                "a2a_run_delegation_refused",
                {"work_item_id": item_id, "reason": refused.reason},
            )
            return ReclaimOutcome(item_id, "failed")
        return ReclaimOutcome(item_id, "resumed")

    async def _claim(
        self, engine: Any, item_id: str, candidate: ReclaimCandidate
    ) -> Any:
        """The claim under the worker that asks for the person of the run at each step."""
        worker = await self._authority.runs.worker_of_item(
            engine, candidate.item, session=candidate.session
        )
        with _refusals_of(worker):
            claim = await asyncio.to_thread(
                work_items.claim_specific,
                worker or engine,
                item_id,
                token=f"arbora-a2a-reclaim:{item_id}",
                lease_ttl_s=self._lease_ttl_s,
                now=self._clock(),
            )
        return held_claim(claim, worker)

    async def _fail(self, engine: Any, item: Mapping[str, Any], reason: str) -> None:
        """Final ``failed`` event first, then ``CancelWorkItem`` (the commit)."""
        item_id = str(item["work_item_id"])
        metadata = item.get("metadata") or {}
        log = self._authority.events
        if log is not None and not metadata.get(FAILURE_KEY):
            await log.publish(
                item_id,
                {
                    "task_id": item_id.removeprefix(_PREFIX),
                    "context_id": str(metadata.get("a2a_context_id") or ""),
                    "kind": "status-update",
                    "state": "failed",
                    "final": True,
                },
                claim=None,
                metadata={FAILURE_KEY: reason},
            )
        await asyncio.to_thread(
            work_items.cancel_work_item,
            engine,
            item_id,
            reason=reason,
            now=self._clock(),
        )
        if log is not None:
            log.notify(item_id)

    async def run_once(self) -> list[ReclaimOutcome]:
        """Reclaim every expired-lease item now visible; one failure never stops the rest."""
        outcomes: list[ReclaimOutcome] = []
        candidates = await asyncio.to_thread(lambda: list(self._candidates()))
        for candidate in candidates:
            try:
                outcomes.append(await self.reclaim(candidate))
            except Exception:
                logging.getLogger(__name__).debug(
                    "the next poll retries this item", exc_info=True
                )
                self._emit(
                    "a2a_run_reclaim_failed",
                    {"work_item_id": str(candidate.item.get("work_item_id"))},
                )
        return outcomes

    async def run(self) -> None:
        """Poll until cancelled."""
        while True:
            try:
                await self.run_once()
            except Exception:
                logging.getLogger(__name__).debug(
                    "the next poll retries", exc_info=True
                )
                self._emit("a2a_run_reclaim_poll_failed", {})
            await self._sleep(self._poll)

    def start(self) -> asyncio.Task[None]:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self.run())
        return self._task

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


class A2ARunReclaimService:
    """The consumer as a host background service: ``run(should_stop)`` until stopped.

    The host's background thread owns the loop; this holds no state beyond the consumer,
    whose every decision reads the engine (ARBORA-A2A-R001.2.2).
    """

    def __init__(self, consumer: A2ARunReclaimConsumer) -> None:
        self.consumer = consumer

    async def run(self, should_stop: Callable[[], bool]) -> None:
        while not should_stop():
            try:
                await self.consumer.run_once()
            except Exception:
                logging.getLogger(__name__).debug(
                    "the next poll retries", exc_info=True
                )
                self.consumer._emit("a2a_run_reclaim_poll_failed", {})
            await self.consumer._sleep(self.consumer._poll)


def build_run_reclaim_service(
    *,
    authority: Any,
    process_session: Callable[[], Any],
    clock: Callable[[], float],
    sleep: Callable[[float], Any] = asyncio.sleep,
    emit: Callable[[str, Mapping[str, Any]], None] | None = None,
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
) -> A2ARunReclaimService:
    """Compose the reclaim consumer for the served host.

    The candidates are the engine's own WorkItem list for the tenant the host serves.
    The tenant session is asked of the process authority at each poll (never kept), and
    the engine's list under it is the only source of what is expired.
    """
    candidates = ExpiredLeaseCandidates(
        authority.work_engine,
        lambda: (process_session(),),
        clock=clock,
        hold_s=authority.runs.hold_s,
    )
    return A2ARunReclaimService(
        A2ARunReclaimConsumer(
            authority=authority,
            candidates=candidates,
            clock=clock,
            work_engine_provider=authority.work_engine,
            sleep=sleep,
            emit=emit,
            poll_interval_s=poll_interval_s,
            lease_ttl_s=authority.runs.hold_s,
        )
    )
