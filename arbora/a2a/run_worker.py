"""Arbora's process as the worker of one run (ARBORA-OPS-R021.4.5.1.2.1).

A caller submits a run; arbora works on it. ``RunWorker`` holds the six calls of that
work and nothing else, for one item and one claim. Only the run and its resume receive
one. The engine compares the submitter it recorded with ``expected_submitter`` in the
claim itself, and each later call carries the fence of that claim. Metadata proves no
owner, because its text comes from the submitter.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from contextvars import copy_context
from functools import partial
from types import MappingProxyType
from typing import Any, NoReturn

from arbora.core.run_end import CANCELLED, RunEnd
from arbora.work_items import REFUSED_KEY, WAITS_KEY

from .event_log import EVENT_SEQ_KEY, EVENTS_LOST_KEY, FAILURE_KEY
from .run_delegation import DELEGATION_ENDED
from .run_questions import DOUBTS_KEY, QUESTIONS_KEY

__all__ = [
    "CANCELLED",
    "CLAIM_REFUSED",
    "HeldClaim",
    "RESULT_NOT_KNOWN",
    "RunWorker",
    "RunWorkerRefused",
    "SUBMITTER_CHECK",
    "TAKEN_OVER",
    "accepted_at",
    "lease_kept",
    "refusal_text",
    "require_held",
    "worker_of",
]

logger = logging.getLogger(__name__)

#: The entry of the engine's operation list that says it knows the submitter of an item.
SUBMITTER_CHECK = "ClaimWorkItem.expected_submitter"
#: The states of an item that no worker holds and that has not ended.
_WAITING = frozenset({"submitted", "ready"})
_MISMATCH = "WORK_ITEM_SUBMITTER_MISMATCH"
#: The engine refused the claim of a run that arbora had accepted.
CLAIM_REFUSED = "RUN_CLAIM_REFUSED"
#: Another worker holds the run now, or its lease has passed.
TAKEN_OVER = "RUN_TAKEN_OVER"
#: Arbora ended while it worked on the run, so nobody knows how far the run came.
INTERRUPTED = "RUN_INTERRUPTED"
#: The agent of a step was interrupted, or its end is not on the record.
RESULT_NOT_KNOWN = "RESULT_NOT_KNOWN"
_NOT_FOUND = "RUN_NOT_FOUND"
#: The engine's answers to a record that comes from a worker without the live lease, or
#: from the second of two that write.
_NOT_THE_HOLDER = frozenset(
    {"CHECKPOINT_FENCE_STALE", "CONFLICT", "LEASE_HELD_BY_ANOTHER"}
)
_PROTECTED = "RUN_RECORD_PROTECTED"


def _reached(bound: str) -> str:
    """What a person reads about a run that met a bound: it has no answer."""
    return f"The run stopped at a bound before it had an answer: {bound}."


def _raisable(bound: str, field: str) -> str:
    """The same for a bound of the operator, with the name of its setting."""
    return f"{_reached(bound)} An operator raises {field} in ARBORA_RUN_BOUNDS."


#: Every reason that a run's record and its last event may name, with its plain text.
_TEXT: Mapping[str, str] = MappingProxyType(
    {
        "PERSON_DISABLED": "The account that started this run is disabled.",
        "RIGHT_LOST": "The account that started this run lost a right that the run needs.",
        "SESSIONS_ENDED": "An administrator ended all sessions of the account that started this run.",
        "IDEMPOTENCY_CONFLICT": "Another run already has the key of this step, so its agent was not started.",
        "DELEGATION_REVOKED": "The permission of this run was taken back.",
        "DELEGATION_INVALID": "Arbora could not read the permission of this run, so its agent was not started.",
        DELEGATION_ENDED: "The longest time that a run may take has passed. An operator raises ARBORA_RUN_MAX_LIFETIME_SECONDS.",
        "STANDING_UNAVAILABLE": "Arbora could not check the rights of the account that started this run.",
        CLAIM_REFUSED: "The engine did not give this run to arbora.",
        CANCELLED: "The account that started this run stopped it.",
        INTERRUPTED: "A restart of arbora interrupted this run. Please start it again. An approval that was given for it may have been used. It allows nothing more.",
        TAKEN_OVER: "Another process of arbora took this run over.",
        RESULT_NOT_KNOWN: "Its agent was interrupted, so arbora does not know its result.",
        RunEnd.RUN_FAILED: "The run failed.",
        RunEnd.REQUESTS_USED_UP: _raisable(
            "the number of its model requests", "requests"
        ),
        RunEnd.TOKENS_USED_UP: _raisable("the number of its tokens", "tokens"),
        RunEnd.BUDGET_USED_UP: "The budget of this work is used up: the next model request needs more than what is left, so none started. The work is not complete. What is done stays done. A person can raise the budget and go on with it.",
        RunEnd.BUDGET_NOT_KNOWN: "Arbora could not read or write what this work used of its budget, so no further model request started.",
        RunEnd.PRICE_NOT_KNOWN: "The budget of this work limits its cost, but the model has no price. An operator adds price to the model, or a person names a budget without a cost.",
        RunEnd.MODEL_GONE: "The model that was chosen for this work is not configured any more. Nothing else took its place. Choose another model and start again.",
        RunEnd.TOOL_CALLS_USED_UP: _raisable(
            "the number of its tool calls", "tool_calls"
        ),
        RunEnd.TIME_USED_UP: _raisable("the time that it may work", "seconds"),
        RunEnd.WAITED_TOO_LONG: _reached("the time that it may wait"),
        RunEnd.OPEN_TOO_LONG: _raisable(
            "the time from its start to its end", "open_seconds"
        ),
        RunEnd.ANSWER_CUT_OFF: _reached("the length of one answer of the model"),
        RunEnd.ANSWER_FILTERED: "The content filter of the model ended its answer, so the run has no answer.",
        RunEnd.ANSWER_BROKEN: "The model ended its answer with an error, so the run has no answer.",
        RunEnd.PLAN_TOO_LONG: _raisable("the number of steps of its plan", "steps"),
        RunEnd.BOUND_MET: _reached("one that its harness did not name"),
        RunEnd.REFUSED_AGAIN: "The model sent the same refused call again and again, so arbora stopped the run. It has no answer.",
        RunEnd.QUESTIONS_USED_UP: _raisable(
            "the number of its questions that are open or got a no", "program.questions"
        ),
        RunEnd.NO_PLACE_AT_MODEL: "The run got no place at the model in the time that the operator allows. Please start it again later.",
        RunEnd.PAUSED_TOO_LONG: "The run was paused for longer than the operator allows.",
        RunEnd.CONNECTOR_NOT_READY: "A connector that the run needs was not ready in the time that the operator allows. Please start the run again later.",
        RunEnd.STOPPED_BY_RULE: "A rule of its plan stopped the run before it had an answer.",
        RunEnd.EVENTS_NOT_STORED: "Arbora could not store what this run did, so its record is not complete and it has no answer.",
        RunEnd.RUN_CANCELLED: "The run was cancelled.",
        RunEnd.END_UNKNOWN: "The run ended in a way that arbora does not know, so it has no answer.",
        _NOT_FOUND: "This run does not belong to the account that started it.",
        _PROTECTED: "The run tried to change a protected part of its record.",
    }
)
#: What the work on a run may change in its record. Owner, delegation, route and task stay.
_WRITABLE = frozenset(
    {
        EVENT_SEQ_KEY,
        EVENTS_LOST_KEY,
        FAILURE_KEY,
        QUESTIONS_KEY,
        DOUBTS_KEY,
        WAITS_KEY,
        REFUSED_KEY,
    }
)
#: A lease is renewed when a third of it has passed.
_RENEW_PART = 3
#: Only renewals use these threads, so nothing else that waits delays one.
_RENEWERS = ThreadPoolExecutor(4, thread_name_prefix="arbora-run-hold")


#: Why a run ends whose renewal did not leave it with its worker.
_NOT_HELD = MappingProxyType({"cancelled": CANCELLED, "lost": TAKEN_OVER})
#: What a person reads about the work of an ended run, by whether it had begun.
_DONE = MappingProxyType(
    {True: "What the run did before stays done.", False: "Nothing was done."}
)
_PERHAPS_DONE = "Look first at what the run may already have done."


class RunWorkerRefused(PermissionError):
    """Arbora may not go on with this run; ``reason`` is a closed code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def end_sentence(reason: str) -> str | None:
    """The plain text of why a run ended or did not start; ``None`` for an unknown code."""
    from arbora.api.domain.agent_host.agent_refusal import refusal_sentence

    return refusal_sentence(reason) or _TEXT.get(reason)


def refusal_text(reason: str, *, worked: bool) -> str:
    """What a person reads about a run that arbora ended; ``worked`` when it had begun."""
    text = _TEXT.get(reason, _TEXT[CLAIM_REFUSED])
    done = _DONE[worked] if reason != INTERRUPTED else _PERHAPS_DONE
    return f"{text} {done}"


class HeldClaim(dict[str, Any]):
    """The claim of a run together with the worker that holds it."""

    def __init__(self, claim: Mapping[str, Any], worker: RunWorker) -> None:
        super().__init__(claim)
        self.worker = worker


def held_claim(claim: dict[str, Any] | None, worker: RunWorker | None) -> Any:
    """``claim`` bound to the worker that holds it; as it is without one."""
    if claim is None or worker is None:
        return claim
    return HeldClaim(claim, worker)


def worker_of(claim: Any) -> RunWorker | None:
    """The worker of a held claim, ``None`` for a claim under the caller's own session."""
    return claim.worker if isinstance(claim, HeldClaim) else None


def accepted_at(engine: Any, tenant: str, item_id: str) -> int | None:
    """When the engine accepted a run, in seconds.

    ``None`` when nobody can say, so nobody can say either whether the run may go on.
    """
    at_ms = accepted_ms(engine, tenant, item_id)
    return None if at_ms is None else at_ms // 1000


def accepted_ms(engine: Any, tenant: str, item_id: str) -> int | None:
    """The time of the first entry of a run's history; the run itself does not hold it."""
    try:
        page = engine.work_items.list_transitions(
            tenant=tenant, work_item_id=item_id, cursor=None, limit=1
        )
        return int(page["entries"][0]["at_ms"])
    except Exception:
        logger.warning("the start of run %s could not be read", item_id, exc_info=True)
        return None


def _fence_of(row: Mapping[str, Any], holder: str) -> tuple[str, int, int]:
    return (
        str(row.get(holder) or ""),
        int(row.get("lease_epoch") or 0),
        int(row.get("fencing_token") or 0),
    )


class RunWorker:
    """The six worker calls of one run, sent as arbora's process.

    ``door`` holds the engine's WorkItem calls under the process identity and the tenant
    of the verified session. ``standing`` answers why the submitter may not go on, or
    ``None``; it asks the engine, because a running job keeps the session it began with.
    """

    def __init__(
        self,
        door: Any,
        *,
        graph: str,
        tenant: str,
        submitter: str,
        standing: Callable[[], str | None],
        records: Any = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._door = door
        #: The engine under the process identity, for the checkpoint and the plan.
        self._records = records
        self.work_item_graph = graph
        self._submitter = {"principal": submitter, "tenant": tenant}
        self._standing = standing
        self._clock = clock
        self._item = ""
        self._fence: tuple[str, int, int] | None = None
        self._until = 0.0
        #: Why this worker had to stop, once it had to; the first reason stays.
        self.refused: str | None = None
        #: Whether the run has passed the check before an effect at least once.
        self.worked = False
        #: When the lease ends by the engine's clock; a renewal moves it.
        self.lease_expires_at_ms: int | None = None

    @property
    def work_items(self) -> RunWorker:
        return self

    def get(self, *, tenant: str, work_item_id: str) -> Any:
        return self._door.get(tenant=tenant, work_item_id=work_item_id)

    def claim(self, request: Mapping[str, Any]) -> Any:
        """Claim the submitter's own run. Held by somebody else answers as before.

        The right is asked first. Without it the claim serves only to end the run with
        that reason: ``refused`` is set, so no effect and no success follows it. The
        submitter may be disabled and could not cancel the run.
        """
        if request.get("tenant_ref") != self._submitter["tenant"]:
            raise RunWorkerRefused(_NOT_FOUND)
        self.refused = self.refused or self._standing()
        asked = {**request, "expected_submitter": self._submitter["principal"]}
        try:
            answer = self._door.claim(asked)
        except Exception as failed:
            if getattr(failed, "code", None) == _MISMATCH:
                raise RunWorkerRefused(_NOT_FOUND) from failed
            raise
        if answer.get("claimed"):
            if answer.get("submitter") != self._submitter:
                raise RunWorkerRefused(_NOT_FOUND)
            self._item = str(request["work_item_id"])
            self._fence = _fence_of(answer, "lease_holder_ref")
            self._until = self._clock() + int(request["lease_ms"]) / 1000
            self.lease_expires_at_ms = answer.get("lease_expires_at_ms")
        return answer

    def renew(self, **fields: Any) -> Any:
        self._require_claim(fields)
        self._require_right_to_wait()
        asked_at = self._clock()
        answer = self._door.renew(**fields)
        if not answer.get("renewed"):
            self.lose()
            self._refuse(TAKEN_OVER)
        self._until = asked_at + int(fields["lease_ms"]) / 1000
        self.lease_expires_at_ms = answer.get("lease_expires_at_ms")
        self._heed_cancel(answer)
        return answer

    def _heed_cancel(self, answer: Mapping[str, Any]) -> None:
        """Stop when the engine noted, with the lease, that the person cancelled."""
        if answer.get("cancel_requested"):
            self._refuse(CANCELLED)

    def mark_effect_started(self, **fields: Any) -> Any:
        self._require_claim(fields)
        self.require_effect()
        return self._door.mark_effect_started(**fields)

    def defer(self, **fields: Any) -> Any:
        self._require_claim(fields)
        return self._door.defer(**fields)

    def cas_metadata(self, **fields: Any) -> Any:
        """Move the run's own record on; every other key keeps the value that was read."""
        lease = fields.get("expected_lease") or {}
        self._require_claim({**fields, **lease, "worker_id": lease.get("worker_ref")})
        before, after = fields["expected_metadata"], fields["set_metadata"]
        changed = {k for k in {*before, *after} if before.get(k) != after.get(k)}
        if changed - _WRITABLE:
            raise RunWorkerRefused(_PROTECTED)
        return self._door.cas_metadata(**fields)

    async def record(
        self, send: Callable[..., Awaitable[Any]], request: Mapping[str, Any]
    ) -> Any:
        """Write the checkpoint or the plan of the run as the holder of its lease.

        Only the worker with the live lease writes them. When the engine knows another
        one, this worker ends here and causes no later effect.
        """
        self._require_claim(request, item=self._item)
        self._require_lease()
        try:
            return await send(
                self._records,
                {"request": dict(request)},
                self.work_item_graph,
                idempotency_key=request["idempotency_key"],
            )
        except Exception as failed:
            if getattr(failed, "code", None) not in _NOT_THE_HOLDER:
                raise
            self.lose()
            self.refused = self.refused or TAKEN_OVER
            raise RunWorkerRefused(self.refused) from failed

    def commit_result(
        self,
        *,
        outcome: str,
        now_ms: int,
        idempotency_key: str,
        result_ref: str | None = None,
        error_ref: str | None = None,
        retryable: bool = False,
        run_completion: Mapping[str, Any] | None = None,
        **fence: Any,
    ) -> Any:
        """End the run. Any end but a success can be recorded without the right."""
        self._require_claim(fence)
        if set(fence) != {
            "tenant",
            "work_item_id",
            "worker_id",
            "lease_epoch",
            "fencing_token",
        }:
            raise RunWorkerRefused(_PROTECTED)
        if outcome == "succeeded":
            self._require_right()
        completion = (
            {} if run_completion is None else {"run_completion": run_completion}
        )
        return self._door.commit_result(
            outcome=outcome,
            now_ms=now_ms,
            idempotency_key=idempotency_key,
            result_ref=result_ref,
            error_ref=error_ref,
            retryable=retryable,
            **completion,
            **fence,
        )

    def mark_unclaimed(self, item_id: str, reason: str) -> bool:
        """Write why a run ends that nobody ever claimed; ``False`` when it may not.

        It is the one write without a claim. It sets the failure code and nothing else, on
        an item of this submitter that waits.
        """
        if reason not in _TEXT:
            raise RunWorkerRefused(_PROTECTED)
        tenant = self._submitter["tenant"]
        row = self._door.get(
            tenant=tenant, work_item_id=item_id, include_submitter=True
        )
        if row is None or row.get("submitter") != self._submitter:
            return False
        if row.get("status") not in _WAITING:
            return False
        before = dict(row.get("metadata") or {})
        answer = self._door.cas_metadata(
            tenant=tenant,
            work_item_id=item_id,
            expected_status=[str(row["status"])],
            now_ms=time.time_ns() // 1_000_000,
            expected_metadata=before,
            set_metadata={**before, FAILURE_KEY: reason},
        )
        return bool(answer.get("outcome") == "applied")

    def stop(self, reason: str) -> None:
        """Let no later effect and no success through; the claim stays, to end the run."""
        self.refused = self.refused or reason

    def lose(self) -> None:
        """The claim is gone: no effect and no write of this worker follows."""
        self._until = 0.0

    def require_effect(self) -> None:
        """Refuse an effect without a live claim or without the submitter's right.

        A worker that was refused once stays refused, so a run that catches the refusal
        causes no later effect.
        """
        if self.refused is None:
            self._require_lease()
        self._require_right()
        self.worked = True

    async def effect(self) -> None:
        """:meth:`require_effect` for the serving loop."""
        await asyncio.to_thread(self.require_effect)

    def refuse(self, reason: str) -> NoReturn:
        """End the run with ``reason``: this step and every later one is refused."""
        self._refuse(reason)

    def _refuse(self, reason: str) -> NoReturn:
        self.refused = self.refused or reason
        raise RunWorkerRefused(self.refused)

    def _require_lease(self) -> None:
        if self._fence is None or self._clock() >= self._until:
            self._refuse(TAKEN_OVER)

    def _require_right(self) -> None:
        reason = self.refused or self._standing()
        if reason is not None:
            self._refuse(reason)

    def _require_right_to_wait(self) -> None:
        """A run whose time is over may still wait for its person; its next step is refused."""
        reason = self.refused or self._standing()
        if reason not in (None, DELEGATION_ENDED):
            self._refuse(reason)

    def _require_claim(self, fields: Mapping[str, Any], *, item: str = "") -> None:
        """Refuse other names than the claim's; a plan names its run and no ``item``."""
        same = (
            self._fence is not None
            and fields.get("tenant") == self._submitter["tenant"]
            and fields.get("work_item_id", item) == self._item
            and _fence_of(fields, "worker_id") == self._fence
        )
        if not same:
            raise RunWorkerRefused(_NOT_FOUND)


async def _renew_in_time(renew: Callable[[], Any], limit_s: float) -> None:
    """Renew on a thread of its own; without an answer in time it counts as failed."""
    call = partial(copy_context().run, renew)
    loop = asyncio.get_running_loop()
    await asyncio.wait_for(loop.run_in_executor(_RENEWERS, call), limit_s)


async def _renew_again(
    renew: Callable[[], Any], failures: int, limit_s: float
) -> tuple[int, Exception | None]:
    """Renew once: the failures in a row, and the error that ends the run."""
    try:
        await _renew_in_time(renew, limit_s)
    except Exception as failed:
        logger.warning("the lease of a run was not renewed", exc_info=True)
        failures += 1
        return failures, None if _may_retry(failed, failures) else failed
    return 0, None


def _may_retry(failed: Exception, failures: int) -> bool:
    """Whether the lease still holds long enough for one more renewal."""
    return not isinstance(failed, RunWorkerRefused) and failures < _RENEW_PART - 1


def require_held(renewal: str) -> None:
    """Refuse to go on when a renewal did not leave the run with its worker."""
    if renewal != "held":
        raise RunWorkerRefused(_NOT_HELD[renewal])


def _lost(worker: RunWorker | None, failed: Exception) -> str:
    """Close a worker whose lease is gone; the reason that its run ends with."""
    reason = str(getattr(failed, "reason", TAKEN_OVER))
    if worker is None:
        return reason
    worker.lose()
    worker.refused = worker.refused or reason
    return worker.refused


@asynccontextmanager
async def lease_kept(
    worker: RunWorker | None,
    renew: Callable[[], Any],
    *,
    lease_s: float,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> AsyncIterator[None]:
    """Renew the claim while the body runs; end the body when that fails.

    One failed renewal is tried again while the lease still holds; a refusal is final.
    ``worker`` is ``None`` for a run of the process itself.

    The body is cancelled at its next await and then raises :class:`RunWorkerRefused`,
    so a run that another worker took over causes no further effect.
    """
    body = asyncio.current_task()
    assert body is not None
    refused: list[RunWorkerRefused] = []

    # Two waits and one lost renewal end before the lease does.
    part = lease_s / _RENEW_PART

    async def keep() -> None:
        failures = 0
        while True:
            await sleep(part)
            failures, final = await _renew_again(renew, failures, part / 2)
            if final is not None:
                refused.append(RunWorkerRefused(_lost(worker, final)))
                body.cancel()
                return

    keeper = asyncio.create_task(keep())
    try:
        yield
    except asyncio.CancelledError:
        if not refused:
            raise
        body.uncancel()
        raise refused[0] from None
    finally:
        keeper.cancel()
        await asyncio.gather(keeper, return_exceptions=True)
