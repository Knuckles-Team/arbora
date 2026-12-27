"""Running a claimed WorkItem: the agent turn, its reply, the outcome commit and the published events (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import AsyncIterator as _AsyncIterator
from collections.abc import Callable as _Callable
from collections.abc import Mapping as _Mapping
from contextlib import ExitStack, asynccontextmanager
from functools import partial
from types import MappingProxyType
from typing import Any, NamedTuple

from scion_sdk.privacy import persistence_reference

from arbora.access.call_words import DeclaredOf
from arbora.core.call_secrets import call_secrets, hidden
from arbora.core.caller_line import no_line

logger = logging.getLogger(__name__)


_WORK_ITEM_PREFIX = "workitem:orchestrator:"


from arbora.core.run_end import RunEnd, RunEnded
from arbora.security.actor_context import SessionUse
from arbora.work_items import RUN_HOLD_SECONDS, RequestedOutcome

from . import run_waits
from .run_end_notes import kept_run, note_of, refusal_part
from .run_events import nothing_said
from .run_session import owner_session, run_ends_at, working_session, works_in
from .run_stop import RunStops
from .run_worker import INTERRUPTED

_TERMINAL = frozenset({"succeeded", "failed", "cancelled", "dead_letter"})


_MAX_OUTPUT_CHARS = 65_536


def _delegated_tools(
    checked: tuple[str, ...], held: tuple[str, ...] | None
) -> tuple[str, ...]:
    """The checked agent's tools bounded by the run's delegation, when it has one.

    A delegation carries the scopes its delegator held. A tool is offered only when
    every scope it requires is among them; a tool with no declared requirement is not
    offered, so the bound never widens.
    """
    if held is None:
        return checked
    from arbora.core.agent_names import TOOL_REQUIRED_SCOPES

    granted = frozenset(held)
    return tuple(
        tool
        for tool in checked
        if tool in TOOL_REQUIRED_SCOPES and TOOL_REQUIRED_SCOPES[tool] <= granted
    )


def _refusal_reason(failed: Exception) -> str | None:
    """The closed reason of a run that arbora refused; no text of any other failure."""
    from .agent_start import AgentStartRefused
    from .run_worker import RunWorkerRefused

    if isinstance(failed, AgentStartRefused | RunWorkerRefused | RunEnded):
        return failed.reason
    return None


def _state_of(failed: Exception) -> RequestedOutcome:
    """The state of a run without a result, from the closed list of its ends."""
    return failed.state if isinstance(failed, RunEnded) else "failed"


#: The failure of an attempt that is none: the run waits for the word of its person.
_PUT_ASIDE = "put aside"


def _renew_hold(work_engine: Any, item_id: str, claim: Any, hold_s: float) -> None:
    """Hold a run for one more term; refused after a stop or when another worker has it."""
    from arbora import work_items

    from .run_worker import require_held, worker_of

    works = worker_of(claim) or work_engine
    require_held(work_items.renewal(works, item_id, claim, lease_ttl_s=hold_s))


async def _last_check(worker: Any) -> None:
    """Ask once more for the person of the run; the process asks nobody for its own."""
    if worker is not None:
        await worker.effect()


def _submitter_of(item: _Mapping[str, Any]) -> str:
    """Whom the engine names as the submitter of a run; refused when it names nobody."""
    from .run_delegation import RunDelegationRefused

    submitter = str((item.get("submitter") or {}).get("principal") or "")
    if not submitter:
        raise RunDelegationRefused("submitter")
    return submitter


#: The A2A state of a run's last event by the outcome of its attempt; the rest failed.
_END_STATE = MappingProxyType({"succeeded": "completed", "cancelled": "canceled"})


#: The end of an attempt that names no reason of its own.
_UNNAMED = MappingProxyType(
    {"failed": RunEnd.RUN_FAILED, "cancelled": RunEnd.RUN_CANCELLED}
)


async def _given_up(observer: Any, reason: str) -> None:
    """Replace the streamed text; the run gets its end also when that fails.

    Another writer of the run is no failure to pass over: this one stops there.
    """
    from .event_log import A2AEventFenceLost

    try:
        await observer.give_up(reason)
    except A2AEventFenceLost:
        raise
    except Exception:
        logger.warning("the streamed text of a run is not replaced", exc_info=True)


#: The waits before the end of a run is written again, all within its hold.
_WRITE_AGAIN_S = (1.0, 5.0)


async def _stored(write: _Callable[[], Any]) -> Any:
    """Write the end of a run; a write that found no answer is made again.

    A refusal is final. If no write lands, the hold of the run passes and arbora ends it
    (ARBORA-A2A-R001.2.2.4).
    """
    from .run_worker import RunWorkerRefused

    for wait in _WRITE_AGAIN_S:
        try:
            return await asyncio.to_thread(write)
        except RunWorkerRefused:
            raise
        except Exception:
            logger.warning("the end of a run was not stored yet", exc_info=True)
            await asyncio.sleep(wait)
    return await asyncio.to_thread(write)


class _Attempt(NamedTuple):
    """What one agent attempt produced: its outcome, refs, usage and reply."""

    outcome: RequestedOutcome
    result_ref: str | None
    error_ref: str | None
    usage: Any
    reply: str | None
    #: The closed reason of a run that arbora refused; the task shows it as its error.
    failure: str | None = None


def _attempt_without_result(exc: Exception, item_id: str, own: str) -> _Attempt:
    """The attempt of a run that failed, or that was put aside and has not ended."""
    if isinstance(exc, run_waits.RunPutAside):
        return _Attempt("failed", None, None, exc.usage, None, _PUT_ASIDE)
    from arbora.agent_runs import failed_run_usage

    kind = type(exc).__name__
    logger.warning("A2A run %s failed: %s: %s", item_id, kind, str(exc)[:300])
    return _Attempt(
        _state_of(exc),
        None,
        persistence_reference("error", kind, namespace="arbora-a2a"),
        failed_run_usage(exc, own),
        None,
        _refusal_reason(exc),
    )


def _refused_attempt(reason: str, usage: Any = None) -> _Attempt:
    """The failed attempt of a run whose person may not go on."""
    error = persistence_reference("error", reason, namespace="arbora-a2a")
    return _Attempt("failed", None, error, usage, None, reason)


def _loss_note(observer: Any) -> dict[str, bool]:
    """What the record says about an event of the run that was not stored."""
    from .event_log import EVENTS_LOST_KEY

    return {EVENTS_LOST_KEY: True} if getattr(observer, "lost", False) else {}


def _with_its_loss(observer: Any, attempt: _Attempt) -> _Attempt:
    """``attempt``, named by the event that was not stored when nothing else names it."""
    unnamed = attempt.outcome == "failed" and attempt.failure in (
        None,
        RunEnd.RUN_FAILED,
    )
    if unnamed and getattr(observer, "lost", False):
        return _refused_attempt(RunEnd.EVENTS_NOT_STORED, attempt.usage)
    return attempt


async def _finished(observer: Any, reply: str | None) -> bool:
    """End the stream with ``reply``; whether somebody publishes it with that."""
    return await observer.finish(reply) if observer is not None else False


def _ended_attempt(reason: str, usage: Any = None) -> _Attempt:
    """The attempt of a run that had to stop: ``cancelled`` when its person asked for it."""
    from .run_worker import CANCELLED

    if reason == CANCELLED:
        return _Attempt("cancelled", None, None, usage, None)
    return _refused_attempt(reason, usage)


def _sign_in_of(session: Any) -> str:
    """The sign-in behind a session, for example the link of a chat."""
    return str(getattr(session.actor, "person_sign_in", "") or "")


def _named_in(item: _Mapping[str, Any]) -> tuple[str, str]:
    """The run and the sign-in that the record of a run names."""
    metadata = item.get("metadata") or {}
    names = ("a2a_run_id", "a2a_client_session_id")
    run_id, sign_in = (str(metadata.get(name) or "") for name in names)
    return run_id, sign_in


def _ends_of(people: Any, sign_in: str, accepted: list[int]) -> Any:
    """Whether the person ended all sessions, or the chat link that started the run."""

    async def ended(principal: str) -> bool:
        return await people.chat_ended(sign_in) or await people.sessions_ended(
            principal, *accepted
        )

    return ended


class RunLifecycle:
    """Runs one claimed WorkItem and publishes what it produced.

    Built from the shared state and the calls it needs, with no reference to
    the authority that owns that state."""

    def __init__(
        self,
        *,
        engine: _Callable[..., Any],
        executor: _Callable[[], Any],
        clock: _Callable[[], Any],
        delegation_reader: _Callable[[], Any],
        standing_reader: _Callable[[], Any],
        people: Any,
        seconds: float,
        events: _Callable[[], Any],
        hosted_invocation: _Callable[[], Any],
        outputs: Any,
        push: _Callable[[], Any],
        task_plan_config: _Callable[[], Any],
        native_runs: _Callable[[], bool],
        agents: Any,
        history: Any = None,
        pauses: Any = None,
    ) -> None:
        self._engine = engine
        #: Reads the earlier turns of a conversation (ARBORA-A2A-R040).
        self._history = history
        #: Holds a run that a person has paused (ARBORA-CAPACITY-R756.1).
        self._pauses = pauses
        self.hold_s = getattr(pauses, "hold_s", RUN_HOLD_SECONDS)
        self._places = run_waits.WaitingPlaces()
        self._get_executor = executor
        self._get_clock = clock
        self._get_delegation_reader = delegation_reader
        self._get_standing_reader = standing_reader
        #: The engine's directory of people; it is asked by a person's id alone.
        self._people = people
        #: How long the delegation of a run lasts, unless the run is part of another.
        self.seconds = seconds
        self._get_events = events
        self._get_hosted_invocation = hosted_invocation
        #: What the tools of the host's fleet say of their secrets (ARBORA-A2A-R022.5).
        self.declared: DeclaredOf = nothing_said
        self.outputs = outputs
        #: The stop of all agents (ARBORA-OPS-R022.2.36), asked here and at each start.
        self.stops = RunStops(getattr(pauses, "stops", None))
        agents.use_stops(self.stops.everywhere)
        self._get_push = push
        self._get_task_plan_config = task_plan_config
        self._native_runs = native_runs
        #: The one check of an agent before its model is called.
        self._agents = agents

    def _agent_executor(self) -> Any:
        if self._get_executor() is None:
            raise RuntimeError("the agent run port is not composed")
        return self._get_executor()

    async def _admitted(
        self, work_engine: Any, item_id: str, agent_name: str, session: Any
    ) -> tuple[tuple[str, ...], Any]:
        """The routed tool subset and the checked agent, both from the durable item.

        Every attempt checks again: the agent must still be published and still be the
        definition its run was admitted with (ARBORA-OPS-R872).
        """
        from arbora import work_items

        from .agent_start import DEFINITION_KEY, AgentStartRefused, as_recorded
        from .template_start import route_of
        from .tool_subset import selected_tools_of

        item = await asyncio.to_thread(work_items.get_work_item, work_engine, item_id)
        metadata = (item or {}).get("metadata") or {}
        admitted = metadata.get(DEFINITION_KEY)
        if not isinstance(admitted, str) or not admitted:
            raise AgentStartRefused("agent_definition_missing")
        checked = await self._agents.check_route(
            route_of(metadata, agent_name), str(session.tenant), admitted=admitted
        )
        return selected_tools_of(item or {}), as_recorded(checked, metadata)

    async def _execute_claimed_run(
        self,
        work_engine: Any,
        *,
        item_id: str,
        session: Any,
        claim: Any,
        agent_name: str,
        task: str,
        task_id: str,
        context_id: str,
        run_id: str | None,
        media: dict[str, Any] | None = None,
        observer: Any = None,
        delegated_operations: tuple[str, ...] | None = None,
    ) -> Any:
        """Execute only inside the host's revocable native owner scope."""
        from arbora.api.contracts.agent_control_contracts import AgentExecutionRequest
        from arbora.security.run_rights import run_session as scope_of
        from arbora.security.run_rights import without_approvals

        if (
            self._get_task_plan_config() is not None
            and self._get_hosted_invocation() is None
        ):
            raise RuntimeError("UPGRADE_REQUIRED: hosted task-plan invocation")
        # The run's claim, stream and tools hold no scope that decides approvals.
        # The engine refuses a session that differs from the bound one, so it is bound too.
        run_session = without_approvals(session)
        acting_scope = scope_of(run_session)
        subset, checked = await self._admitted(
            work_engine, item_id, agent_name, run_session
        )
        tools = _delegated_tools(checked.tools, delegated_operations)
        waits = await self._waits_of(
            work_engine,
            item_id,
            claim,
            checked,
            task_id=task_id,
            context_id=context_id,
        )
        with ExitStack() as scopes:
            self._enter_scopes(
                scopes,
                acting_scope,
                work_engine,
                item_id=item_id,
                session=session,
                run_session=run_session,
                claim=claim,
                task_id=task_id,
                context_id=context_id,
                run_id=run_id,
                observer=observer,
                subset=subset,
                definition=dataclasses.replace(checked, tools=tools),
                waits=waits,
            )
            return await self._agent_executor().execute_agent(
                AgentExecutionRequest(
                    agent_name=agent_name,
                    task=task,
                    run_id=run_id or task_id or None,
                    allowed_tools=tools,
                    **(media or {}),
                ),
                session=run_session,
            )

    async def _waits_of(
        self, work_engine: Any, item_id: str, claim: Any, checked: Any, **names: str
    ) -> Any:
        """The questions that the calls of this run wait for."""
        from arbora import work_items

        # Only a first run is taken up again, and only its own record keeps its work.
        first = not getattr(checked, "is_step", False)
        read = partial(work_items.get_work_item, work_engine, item_id)
        return await run_waits.waits_of_run(
            self._get_events(),
            read,
            claim,
            self._places,
            parks=self._native_runs() and first,
            **names,
        )

    def _enter_scopes(
        self,
        scopes: ExitStack,
        acting_scope: Any,
        work_engine: Any,
        *,
        item_id: str,
        session: Any,
        run_session: Any,
        claim: Any,
        task_id: str,
        context_id: str,
        run_id: str | None,
        observer: Any,
        subset: Any,
        definition: Any,
        waits: Any,
    ) -> None:
        """Enter the owner, claim and stream scopes one run executes inside."""
        from arbora import work_items
        from arbora.agent_runs import kept_stream_scope, native_run_scope
        from arbora.current_plan_publication import bind_admitted_claim

        native = self._native_runs()
        scopes.enter_context(acting_scope)
        scopes.enter_context(no_line())
        scopes.enter_context(
            native_run_scope(
                run_id=run_id or task_id,
                task_id=task_id,
                context_id=context_id,
                work_item_id=item_id,
                session=run_session,
                claim=claim,
                owner_graph=work_items.native_owner_graph(work_engine)
                if native
                else None,
                hosted_invocation=self._get_hosted_invocation(),
                tool_subset=subset,
                definition=definition,
                history=self._history,
                pauses=self._pauses,
                waits=waits,
            )
        )
        if self._get_task_plan_config() is not None:
            scopes.enter_context(
                bind_admitted_claim(
                    work_engine,
                    session=run_session,
                    run_id=run_id or task_id,
                    work_item_id=item_id,
                    claim=claim,
                    hosted_invocation=self._get_hosted_invocation(),
                    owner_graph=work_items.native_owner_graph(work_engine),
                )
            )
        if observer is not None:
            scopes.enter_context(kept_stream_scope(run_session, observer))

    async def _claim_or_end(
        self,
        work_engine: Any,
        session: Any,
        item_id: str,
        run_id: str | None,
        *,
        task_id: str,
        context_id: str,
    ) -> dict[str, Any] | None:
        """The held claim; ``None`` when refused, which ends the task, or held elsewhere."""
        from .run_worker import held_claim

        worker = None
        try:
            worker = await self._worker_of_caller(
                work_engine,
                session,
                item_id,
                run_id or task_id,
                sign_in=_sign_in_of(session),
            )
            return held_claim(await self._claim(worker or work_engine, item_id), worker)
        except Exception as failed:
            logger.warning("A2A run %s was not claimed", item_id, exc_info=True)
            await self._end_unclaimed(
                work_engine,
                worker,
                item_id,
                _refusal_reason(failed),
                task_id=task_id,
                context_id=context_id,
            )
            return None

    async def _run(
        self,
        work_engine: Any,
        *,
        item_id: str,
        session: Any,
        agent_name: str,
        task: str,
        task_id: str = "",
        context_id: str = "",
        run_id: str | None = None,
        media: dict[str, Any] | None = None,
    ) -> dict[str, int] | None:
        """Lease the WorkItem, run the agent through the harness, commit the outcome.

        The run takes the task id as its run id, so its RunEvents name the
        task. The fleet agent runs with Arbora's own ``find``/``act`` verbs
        as its tools.

        Arbora's process claims a person's run, and the engine compares the submitter it
        recorded (ARBORA-OPS-R021.4.5.1.2.1). A refused claim ends the task at once with
        the reason. No claim without a refusal means that another worker holds the run.

        The person's token ends here: from the claim to the stored end the run works in
        its own session (ARBORA-A2A-R001.2.2.1).
        """
        names = {"task_id": task_id, "context_id": context_id}
        async with self._held(work_engine, item_id, session, run_id, **names) as held:
            own, claim = held
            if claim is None:
                return None
            return await self._run_claimed(
                work_engine,
                claim,
                item_id=item_id,
                session=own,
                agent_name=agent_name,
                task=task,
                task_id=task_id,
                context_id=context_id,
                run_id=run_id,
                media=media,
            )

    @asynccontextmanager
    async def _held(
        self,
        work_engine: Any,
        item_id: str,
        session: Any,
        run_id: str | None,
        **names: str,
    ) -> _AsyncIterator[tuple[Any, Any]]:
        """The run's own session and its claim; no claim when it ended or is not ours."""
        own_session = await self._own_or_end(
            work_engine, item_id, session, run_id, **names
        )
        if own_session is None:
            yield None, None
            return
        with works_in(own_session, session) as own:
            claim = await self._claim_or_end(work_engine, own, item_id, run_id, **names)
            yield own, claim

    async def _own_or_end(
        self,
        work_engine: Any,
        item_id: str,
        session: Any,
        run_id: str | None,
        **names: str,
    ) -> Any:
        """The session of a run that ``session`` started; ``None`` when the run ended.

        It ends when its delegation is not there: its requests would hold every right of
        the person (ARBORA-A2A-R001.2.2.5).
        """
        from .run_delegation import delegation_of_work
        from .run_worker import RunWorkerRefused

        # The engine may give the task a name of its own; the delegation has the run's.
        now, run = self._get_clock()(), run_id or names["task_id"]
        try:
            return working_session(
                session,
                run_id=run,
                ends_at=run_ends_at(session, now=now, seconds=self.seconds),
                rights_of=self._people.rights,
                delegation=await delegation_of_work(
                    self._get_standing_reader(), session, run
                ),
            )
        except RunWorkerRefused as refused:
            worker = await self._worker_of_caller(
                work_engine,
                session,
                item_id,
                run,
                sign_in=_sign_in_of(session),
            )
            reason = refused.reason
            await self._end_unclaimed(work_engine, worker, item_id, reason, **names)
            return None

    async def _worker_of_caller(
        self,
        work_engine: Any,
        session: Any,
        item_id: str,
        run_id: str,
        *,
        sign_in: str,
        **person: str,
    ) -> Any:
        """Arbora's process as the worker of the caller's run; ``None`` for its own run.

        The end of all sessions ends each run accepted before it, however long the run
        waited for its worker. The end of a chat link ends the runs that it started.
        """
        from .run_delegation import run_standing
        from .run_worker import accepted_at

        accepted: list[int] = []
        door = getattr(work_engine, "run_worker", None)
        if door is None:
            return None
        tenant = str(session.tenant)
        ask = run_standing(
            self._get_standing_reader(),
            tenant=tenant,
            run_id=run_id,
            sessions_ended=_ends_of(self._people, sign_in, accepted),
        )

        def standing(principal: str) -> str | None:
            if not accepted:
                start = accepted_at(work_engine, tenant, item_id)
                if start is None:
                    return "STANDING_UNAVAILABLE"
                accepted.append(start)
            return ask(principal)

        return await asyncio.to_thread(partial(door, standing, **person))

    async def worker_of_item(
        self, work_engine: Any, item: _Mapping[str, Any], *, session: Any
    ) -> Any:
        """The worker for a run that arbora takes up again, bound to who submitted it.

        ``None`` for a run of the process itself.

        Raises:
            RunDelegationRefused: the engine does not name who submitted the run.
        """
        if getattr(work_engine, "run_worker", None) is None:
            return None
        submitter = _submitter_of(item)
        item_id = str(item["work_item_id"])
        run_id, sign_in = _named_in(item)
        return await self._worker_of_caller(
            work_engine,
            session,
            item_id,
            run_id or item_id.removeprefix(_WORK_ITEM_PREFIX),
            sign_in=sign_in,
            submitter=submitter,
        )

    async def _claim(self, works: Any, item_id: str) -> dict[str, Any] | None:
        from arbora import work_items

        return await asyncio.to_thread(
            work_items.claim_specific,
            works,
            item_id,
            token=f"arbora-a2a:{item_id}",
            lease_ttl_s=self.hold_s,
            now=self._get_clock()(),
        )

    async def _end_unclaimed(
        self,
        work_engine: Any,
        worker: Any,
        item_id: str,
        reason: str | None,
        *,
        task_id: str,
        context_id: str,
    ) -> None:
        """End a run that nobody claimed as failed, with the reason, and never wait for it.

        The reason is on the record first, then the last event, then the submitter's own
        cancel. The record says ``failed`` because of the reason (``terminal_state``).
        """
        from arbora import work_items

        from .run_worker import CLAIM_REFUSED

        reason = reason or CLAIM_REFUSED
        if worker is not None:
            await asyncio.to_thread(worker.mark_unclaimed, item_id, reason)
        try:
            await self._publish(
                item_id,
                None,
                task_id=task_id,
                context_id=context_id,
                kind="status-update",
                state="failed",
                final=True,
                failure=reason,
            )
        except Exception:  # the task must end also when its last event is not written
            logger.warning("A2A run %s has no last event", item_id, exc_info=True)
        await asyncio.to_thread(
            work_items.cancel_work_item,
            work_engine,
            item_id,
            reason=reason,
            now=self._get_clock()(),
        )
        if self._get_events() is not None:
            self._get_events().notify(item_id)

    async def end_interrupted(
        self,
        work_engine: Any,
        item: _Mapping[str, Any],
        claim: Any,
        *,
        session: Any,
        why: str = INTERRUPTED,
    ) -> str:
        """End a run that a restart cut off, under the claim that arbora won; the reason.

        No step of the run is repeated. A run whose person may not go on ends with that
        reason instead of ``why``.
        """
        from .run_worker import worker_of

        worker = worker_of(claim)
        if worker is not None:
            worker.stop(why)
        reason = why if worker is None else str(worker.refused)
        metadata = item["metadata"]
        item_id = str(item["work_item_id"])
        task_id = item_id.removeprefix(_WORK_ITEM_PREFIX)
        context_id = str(metadata.get("a2a_context_id") or "")
        attempt = _ended_attempt(reason)
        observer = await self._observer_after_restart(
            item, claim, task_id=task_id, context_id=context_id
        )
        await self._publish_outcome(
            item_id,
            claim,
            observer,
            attempt,
            session=session,
            task_id=task_id,
            context_id=context_id,
            run_id=task_id,
        )
        await self._commit_outcome(
            worker or work_engine,
            item_id,
            claim,
            outcome=attempt.outcome,
            result_ref=attempt.result_ref,
            error_ref=attempt.error_ref,
            task_id=task_id,
            context_id=context_id,
            completion_kwargs=self._completion_kwargs(
                attempt.usage, str(metadata.get("a2a_run_id") or task_id)
            ),
        )
        return reason

    async def _observer_after_restart(
        self, item: _Mapping[str, Any], claim: Any, *, task_id: str, context_id: str
    ) -> Any:
        """The observer of a run whose text went out before the restart.

        Only the event log still knows whether there was any.
        """
        observer = self._run_observer(
            str(item["work_item_id"]), claim, task_id=task_id, context_id=context_id
        )
        if observer is not None:
            observer.streamed = await self._get_events().streamed_text(item, task_id)
        return observer

    async def run_again(
        self, work_engine: Any, item: _Mapping[str, Any], *, session: Any, ends: bool
    ) -> dict[str, int] | None:
        """Begin a run anew that nobody holds, for the person of ``session``.

        It keeps its id, its delegation and its agent (ARBORA-CAPACITY-R756.2). Its rights
        are those of its delegation, never those of the ``session`` that resumes it. With
        ``ends`` it may not begin anew and ends as interrupted.
        """
        from arbora.work_items import BEGINS_ANEW

        kept = kept_run(item)
        names = {"task_id": kept["task_id"], "context_id": kept["context_id"]}
        item_id, run_id = str(item["work_item_id"]), kept["run_id"]
        async with self._held(work_engine, item_id, session, run_id, **names) as held:
            own, claim = held
            if claim is None:
                return None
            if ends:
                await self.end_interrupted(work_engine, item, claim, session=own)
                return None
            claim[BEGINS_ANEW] = True
            return await self._go_on_or_end(work_engine, item, claim, own)

    async def _go_on_or_end(
        self, work_engine: Any, item: _Mapping[str, Any], claim: Any, session: Any
    ) -> dict[str, int] | None:
        """Go on with a resumed run, or end it when its permission gives nothing more."""
        from .run_delegation import RunDelegationRefused

        try:
            return await self._go_on(work_engine, item, claim, session)
        except RunDelegationRefused as refused:
            logger.warning("a resumed run may not go on: %s", refused.reason)
            await self.end_interrupted(
                work_engine, item, claim, session=session, why=refused.why
            )
            return None

    async def _go_on(
        self, work_engine: Any, item: _Mapping[str, Any], claim: Any, session: Any
    ) -> dict[str, int] | None:
        """Work on a resumed run with what it was started with, and never as the person."""
        from arbora.security.anonymous import admitted_actor

        from .run_delegation import DELEGATION_KEY

        kept = item.get("metadata") or {}
        bound = DELEGATION_KEY in kept or self._get_delegation_reader() is not None
        if bound and not admitted_actor(session.actor):
            return await self.resume_reclaimed(
                work_engine, dict(item), claim, session=session
            )
        # The one local person has fixed rights, and no run of theirs has a delegation.
        actor = dataclasses.replace(session.actor, used_by=SessionUse.TAKEN_UP)
        with works_in(session.with_actor(actor), session) as own:
            return await self._run_claimed(
                work_engine,
                claim,
                item_id=str(item["work_item_id"]),
                session=own,
                resumed=True,
                **kept_run(item),
            )

    async def resume_reclaimed(
        self,
        work_engine: Any,
        item: dict[str, Any],
        claim: dict[str, Any],
        *,
        session: Any,
    ) -> dict[str, int] | None:
        """Resume a run whose lease expired, under the claim the consumer won.

        The run restarts under the new lease fence. The harness restores the
        run from ``EngineHostCheckpoint`` (``MERISTEM-BOUNDARY-R043.8``), and the
        event log continues from the committed ``event_seq``: the ``working``
        event of the first attempt is not published again.

        The run works under its own ``agent_run`` delegation (``delegation_id`` of the
        claim), as from its start and never as the host: the delegation's principal must
        be the run's owner, and the run's rights and tools are bounded by the
        delegation's operations. A foreign, absent, revoked or expired delegation raises
        ``RunDelegationRefused`` before any step runs.
        """
        from .run_delegation import resolve_run_delegation

        delegation = await resolve_run_delegation(
            item,
            claim,
            read=self._get_delegation_reader(),
            tenant=str(session.tenant),
        )
        kept = kept_run(item)
        owner = owner_session(
            session,
            delegation,
            await self._people.standing(delegation.principal),
            run_id=kept["run_id"],
            ends_at=delegation.expires_at_ms // 1000,
            rights_of=self._people.rights,
        )
        with works_in(owner, session):
            return await self._run_claimed(
                work_engine,
                claim,
                item_id=str(item["work_item_id"]),
                session=owner,
                resumed=True,
                **kept,
                delegated_operations=delegation.operations,
            )

    async def _run_claimed(
        self,
        work_engine: Any,
        claim: dict[str, Any],
        *,
        item_id: str,
        session: Any,
        agent_name: str,
        task: str,
        task_id: str,
        context_id: str,
        run_id: str | None,
        media: dict[str, Any] | None = None,
        resumed: bool = False,
        delegated_operations: tuple[str, ...] | None = None,
    ) -> dict[str, int] | None:
        """Run the agent under a lease already held and commit its outcome."""
        from .run_worker import worker_of

        with (
            call_secrets(),
            self.stops.working(item_id, worker_of(claim), session) as stop,
        ):
            return await self._work(
                work_engine,
                claim,
                stop,
                item_id=item_id,
                session=session,
                agent_name=agent_name,
                task=task,
                task_id=task_id,
                context_id=context_id,
                run_id=run_id,
                media=media,
                resumed=resumed,
                delegated_operations=delegated_operations,
            )

    async def _work(
        self,
        work_engine: Any,
        claim: dict[str, Any],
        stop: Any,
        *,
        item_id: str,
        session: Any,
        task_id: str,
        context_id: str,
        run_id: str | None,
        resumed: bool,
        **run: Any,
    ) -> dict[str, int] | None:
        """One attempt at a claimed run, from its first event to its commit."""
        from .run_worker import TAKEN_OVER, worker_of

        worker = worker_of(claim)
        if not resumed:
            await self._publish_working(
                item_id, claim, task_id=task_id, context_id=context_id
            )
        observer = self._run_observer(
            item_id, claim, task_id=task_id, context_id=context_id
        )
        attempt = await self._stoppable_attempt(
            stop,
            worker,
            work_engine,
            claim,
            observer,
            item_id=item_id,
            session=session,
            task_id=task_id,
            context_id=context_id,
            run_id=run_id,
            **run,
        )
        if attempt.failure in (TAKEN_OVER, _PUT_ASIDE):
            # The run belongs to whoever claims it next; this worker writes nothing more.
            await self._handed_on(work_engine, item_id, claim, attempt.failure)
            return attempt.usage
        attempt = attempt._replace(reply=hidden(attempt.reply))
        own = run_id or task_id
        attempt = await self._published(
            item_id,
            claim,
            observer,
            _with_its_loss(observer, attempt),
            session=session,
            task_id=task_id,
            context_id=context_id,
            run_id=own,
        )
        await self._commit_outcome(
            worker or work_engine,
            item_id,
            claim,
            outcome=attempt.outcome,
            result_ref=attempt.result_ref,
            error_ref=attempt.error_ref,
            task_id=task_id,
            context_id=context_id,
            completion_kwargs=self._completion_kwargs(attempt.usage, own),
        )
        return attempt.usage

    async def _handed_on(
        self, work_engine: Any, item_id: str, claim: Any, why: str
    ) -> None:
        """The run has not ended: another worker has it, or it waits for its person."""
        if why == _PUT_ASIDE:
            await asyncio.to_thread(run_waits.let_go, work_engine, item_id, claim)
        else:
            await self._say_who_holds(item_id, claim)

    async def _say_who_holds(self, item_id: str, claim: Any) -> None:
        """Log this worker and the run as it is now, so that lost work can be followed."""
        from arbora import work_items

        read = partial(work_items.get_work_item, self._engine()[1], item_id)
        try:
            item = await asyncio.to_thread(read) or {}
        except Exception:
            logger.warning("A2A run %s can not be read", item_id, exc_info=True)
            item = {}
        logger.warning(
            "A2A run %s lost its lease and stopped here: worker %s with token %s; "
            "the run is %s, changed at %s, lease until %s",
            item_id,
            claim.get("lease_holder_ref"),
            claim.get("fencing_token"),
            item.get("status"),
            item.get("updated_at_ms"),
            item.get("lease_expires_at_ms"),
        )

    async def _published(
        self, item_id: str, claim: Any, observer: Any, attempt: _Attempt, **run: Any
    ) -> _Attempt:
        """Write the last events; the attempt whose end is stored after them.

        The end is stored also when they can not be written, and the record then says that
        events are missing (ARBORA-A2A-R001.2.5). Whoever lost the run writes nothing.
        """
        from .event_log import A2AEventFenceLost

        try:
            await self._publish_outcome(item_id, claim, observer, attempt, **run)
        except A2AEventFenceLost:
            raise
        except Exception:
            logger.warning("A2A run %s has no last event", item_id, exc_info=True)
            if attempt.outcome == "succeeded":  # its answer reached nobody
                attempt = _refused_attempt(RunEnd.EVENTS_NOT_STORED, attempt.usage)
            await self._say_events_are_lost(item_id, claim, attempt, **run)
        return attempt

    async def _say_events_are_lost(
        self,
        item_id: str,
        claim: Any,
        attempt: _Attempt,
        *,
        task_id: str,
        context_id: str,
        **_run: Any,
    ) -> None:
        """Tell the end once more; without any event the record alone says it."""
        from .event_log import EVENTS_LOST_KEY, A2AEventFenceLost

        lost = {EVENTS_LOST_KEY: True}
        try:
            await self._publish_end(
                item_id, claim, attempt, lost, task_id=task_id, context_id=context_id
            )
        except A2AEventFenceLost:
            raise
        except Exception:
            logger.warning("A2A run %s can not tell its end", item_id, exc_info=True)
            notes = note_of(attempt.failure, lost)
            await self._note_quietly(item_id, claim, notes)

    async def _note_quietly(self, item_id: str, claim: Any, notes: Any) -> None:
        """Keep ``notes`` in the record; the end of the run is stored also without them."""
        try:
            await self._get_events().note(item_id, notes, claim=claim)
        except Exception:
            logger.warning("A2A run %s has no note", item_id, exc_info=True)

    async def _publish_end(
        self,
        item_id: str,
        claim: Any,
        attempt: _Attempt,
        note: dict[str, Any],
        *,
        task_id: str,
        context_id: str,
    ) -> None:
        """Write the final event.

        It is durable before the result commits, because the lease fence needs that order.
        The stream holds it back until the commit lands.
        """
        await self._publish(
            item_id,
            claim,
            task_id=task_id,
            context_id=context_id,
            kind="status-update",
            state=_END_STATE.get(attempt.outcome, "failed"),
            final=True,
            failure=attempt.failure,
            note=note,
        )

    async def _publish_working(
        self, item_id: str, claim: dict[str, Any], *, task_id: str, context_id: str
    ) -> None:
        """Say that the run works, unless its worker was refused before it began."""
        from .run_worker import worker_of

        if getattr(worker_of(claim), "refused", None) is not None:
            return
        await self._publish(
            item_id,
            claim,
            task_id=task_id,
            context_id=context_id,
            kind="status-update",
            state="working",
        )

    async def _publish_outcome(
        self,
        item_id: str,
        claim: dict[str, Any],
        observer: Any,
        attempt: Any,
        *,
        session: Any,
        task_id: str,
        context_id: str,
        run_id: str,
    ) -> None:
        """Write the reply and the final event of one finished attempt."""
        reply = attempt.reply
        if reply is not None:
            reply = reply[:_MAX_OUTPUT_CHARS]
        answered = await self._end_stream(observer, reply, attempt)
        if reply is not None and not answered:
            await self._publish(
                item_id,
                claim,
                task_id=task_id,
                context_id=context_id,
                kind="artifact-update",
                reply=reply,
            )
        note = await self._questions_note(item_id, session, run_id, attempt)
        await self._publish_end(
            item_id,
            claim,
            attempt,
            {**note, **_loss_note(observer)},
            task_id=task_id,
            context_id=context_id,
        )

    async def _questions_note(
        self, item_id: str, session: Any, run_id: str, attempt: Any
    ) -> dict[str, Any]:
        """The questions that a finished run leaves to its person (ARBORA-A2A-R039)."""
        from arbora.security.session import use_session

        from .run_questions import questions_note

        if attempt.outcome != "succeeded":
            return {}
        actor = {"principal": session.actor.actor_id, "tenant": session.tenant}
        item = {"work_item_id": item_id, "submitter": actor}
        with use_session(session):
            return await questions_note(lambda: self._engine()[0], item, run_id)

    async def _stoppable_attempt(
        self,
        stop: Any,
        worker: Any,
        work_engine: Any,
        claim: Any,
        observer: Any,
        **run: Any,
    ) -> _Attempt:
        """:meth:`_kept_attempt`, ended when its person asks for it."""
        from .run_worker import RunWorkerRefused

        try:
            async with (
                run_waits.let_go_when_cut(work_engine, run["item_id"], claim),
                stop.stoppable(),
                self.stops.watched(stop),
            ):
                return await self._kept_attempt(
                    worker, work_engine, claim, observer, **run
                )
        except RunWorkerRefused as refused:
            self.outputs.forget(run["task_id"])
            return _ended_attempt(refused.reason)

    async def _kept_attempt(
        self,
        worker: Any,
        work_engine: Any,
        claim: dict[str, Any],
        observer: Any,
        **run: Any,
    ) -> _Attempt:
        """:meth:`_attempt` while the lease of the run is renewed."""
        from .run_worker import RunWorkerRefused, lease_kept

        refusal = getattr(worker, "refused", None)
        if refusal is not None:
            return _ended_attempt(refusal)

        renew = partial(_renew_hold, work_engine, run["item_id"], claim, self.hold_s)
        attempt = None
        try:
            async with lease_kept(worker, renew, lease_s=self.hold_s):
                attempt = await self._attempt(work_engine, claim, observer, **run)
                # A run that went on after a refusal did not succeed.
                await _last_check(worker)
        except RunWorkerRefused as refused:
            self.outputs.forget(run["task_id"])
            usage = None if attempt is None else attempt.usage
            return _ended_attempt(refused.reason, usage)
        return attempt

    def _completion_kwargs(self, usage: Any, run_id: str) -> dict[str, Any]:
        """The run completion receipt a native task plan commits with its result."""
        if not self._native_runs():
            return {}
        return {
            "run_completion": {
                "schema_version": 1,
                "run_id": run_id,
                **({"usage": usage} if usage is not None else {}),
            }
        }

    async def _attempt(
        self,
        work_engine: Any,
        claim: dict[str, Any],
        observer: Any,
        *,
        item_id: str,
        session: Any,
        agent_name: str,
        task: str,
        task_id: str,
        context_id: str,
        run_id: str | None,
        media: dict[str, Any] | None,
        delegated_operations: tuple[str, ...] | None,
    ) -> _Attempt:
        """Run the agent once; a failed run is a failed attempt, never an exception."""
        try:
            result = await self._execute_claimed_run(
                work_engine,
                item_id=item_id,
                session=session,
                claim=claim,
                agent_name=agent_name,
                task=task,
                task_id=task_id,
                context_id=context_id,
                run_id=run_id,
                media=media,
                observer=observer,
                delegated_operations=delegated_operations,
            )
            if result.run_id != (run_id or task_id):
                raise RuntimeError("agent result does not belong to this A2A turn")
            output = getattr(result, "output", None)
            self.outputs.remember(task_id, output)
            return _Attempt(
                "succeeded",
                persistence_reference("run", result.run_id, namespace="arbora-a2a"),
                None,
                getattr(result, "usage", None),
                output if isinstance(output, str) and output else None,
            )
        except Exception as exc:
            logger.debug("a run without a result", exc_info=True)
            self.outputs.forget(task_id)
            return _attempt_without_result(exc, item_id, run_id or task_id)

    async def _end_stream(
        self,
        observer: Any,
        reply: str | None,
        attempt: _Attempt,
    ) -> bool:
        """End the stream of the attempt; whether the reply is published with it."""
        if attempt.outcome == "succeeded":
            return await _finished(observer, reply)
        if observer is not None:
            await _given_up(observer, attempt.failure or _UNNAMED[attempt.outcome])
        return False

    async def _commit_outcome(
        self,
        work_engine: Any,
        item_id: str,
        claim: Any,
        *,
        outcome: RequestedOutcome,
        result_ref: str | None,
        error_ref: str | None,
        task_id: str,
        context_id: str,
        completion_kwargs: dict[str, Any],
    ) -> None:
        """Commit the outcome, then wake the streams that wait on it.

        A commit that does not apply moves a ``succeeded`` run to ``failed``
        through the same edge: a final ``failed`` event, then the ``failed``
        commit. The stream delivers the committed state and never the
        ``completed`` event that was written ahead of the commit.
        """
        from arbora import work_items

        failure: str | None = None
        status: str
        # A repeat of a write names the same time, so it is the same request.
        commit = partial(work_items.commit_result, now=self._get_clock()())
        try:
            status = await _stored(
                partial(
                    commit,
                    work_engine,
                    item_id,
                    claim,
                    outcome=outcome,
                    result_ref=result_ref,
                    error_ref=error_ref,
                    **completion_kwargs,
                )
            )
        except Exception as exc:  # the failed edge is the answer
            status = await self._status_without_answer(item_id, outcome, exc)
            failure = _refusal_reason(exc)
            logger.warning("A2A run %s commit failed", item_id, exc_info=True)
        applied = not isinstance(status, str) or status in {"committed", "noop"}
        if applied or status in _TERMINAL or outcome != "succeeded":
            if self._get_events() is not None:
                self._get_events().notify(item_id)
            return
        await self._publish(
            item_id,
            claim,
            task_id=task_id,
            context_id=context_id,
            kind="status-update",
            state="failed",
            final=True,
            failure=failure,
        )
        await _stored(
            partial(
                commit,
                work_engine,
                item_id,
                claim,
                outcome="failed",
                error_ref=persistence_reference(
                    "error", "CommitFailed", namespace="arbora-a2a"
                ),
                **completion_kwargs,
            )
        )
        if self._get_events() is not None:
            self._get_events().notify(item_id)

    async def _status_without_answer(
        self, item_id: str, outcome: RequestedOutcome, failed: Exception
    ) -> str:
        """What stands on the record after a write of the end that got no answer."""
        if await self._has_ended(item_id):
            return "noop"
        if outcome != "succeeded":
            raise failed
        return "commit_failed"

    async def _has_ended(self, item_id: str) -> bool:
        """Whether the record says that the run is over; no answer is not a yes."""
        from arbora import work_items

        try:
            item = await asyncio.to_thread(
                work_items.get_work_item, self._engine()[1], item_id
            )
        except Exception:
            logger.warning("A2A run %s can not be read back", item_id, exc_info=True)
            return False
        return (item or {}).get("status") in _TERMINAL

    async def _publish(
        self,
        item_id: str,
        claim: Any,
        *,
        task_id: str,
        context_id: str,
        kind: str,
        state: str | None = None,
        final: bool = False,
        reply: str | None = None,
        failure: str | None = None,
        note: dict[str, Any] | None = None,
    ) -> None:
        """Write one A2A-visible run event under the run's lease fence."""
        if self._get_events() is not None:
            await self._publish_event(
                item_id,
                claim,
                task_id=task_id,
                context_id=context_id,
                kind=kind,
                state=state,
                final=final,
                reply=reply,
                failure=failure,
                note=note,
            )
        if final and self._get_push() is not None:
            await self._push_terminal(item_id, task_id)

    async def _push_terminal(self, item_id: str, task_id: str) -> None:
        """Submit one push item per registered target of a terminal task (R013.2).

        The task is already terminal, so a failure here never fails the run.
        """
        from arbora import work_items

        try:
            item = await asyncio.to_thread(
                work_items.get_work_item, self._engine()[1], item_id
            )
            if isinstance(item, dict):
                await asyncio.to_thread(self._get_push().enqueue, task_id, item)
        except Exception:  # terminal state is already committed
            logging.getLogger(__name__).exception("a2a push enqueue failed")

    async def _publish_event(
        self,
        item_id: str,
        claim: Any,
        *,
        task_id: str,
        context_id: str,
        kind: str,
        state: str | None,
        final: bool,
        reply: str | None,
        failure: str | None,
        note: dict[str, Any] | None = None,
    ) -> None:
        draft: dict[str, Any] = {
            "task_id": task_id,
            "context_id": context_id,
            "kind": kind,
            "state": state,
            "final": final,
            **refusal_part(task_id, claim, failure),
        }
        if reply is not None:
            draft["artifact"] = {
                "artifactId": f"{task_id}:reply",
                "name": "reply",
                "parts": [{"kind": "text", "text": reply}],
            }
        await self._get_events().publish(
            item_id, draft, claim=claim, metadata=note_of(failure, note)
        )

    def _run_observer(
        self, item_id: str, claim: Any, *, task_id: str, context_id: str
    ) -> Any:
        """The run's stream observer, publishing through the one event log.

        ``None`` when no event log is wired or an enclosing host already
        observes the run. A run in the folder of a person is kept beside its host.
        """
        from arbora.agent_runs import folder_steps, shown_elsewhere

        if self._get_events() is None or shown_elsewhere(item_id):
            return None
        from arbora.api.invoke.screening import screen_settings

        from .run_events import RunEventObserver

        async def publish(draft: dict[str, Any]) -> None:
            await self._get_events().publish(item_id, draft, claim=claim)

        return RunEventObserver(
            publish,
            task_id=task_id,
            context_id=context_id,
            screen=screen_settings(self._get_events().config),
            declared=self.declared,
            steps=folder_steps(item_id),
            show=partial(self._get_events().show, item_id),
        )
