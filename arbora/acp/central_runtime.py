"""The turns of ACP sessions as governed runs of the person (ARBORA-ACP-R001.11.3).

A session in a folder of the server shows only the committed answer of one run. A session
in a folder of the person has many turns, and its run is shown while it works.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Any
from uuid import uuid4

import acp
from pydantic_ai.messages import PartStartEvent, TextPart

from arbora.access.person_clients import PERSON_CLIENTS_SETTING
from arbora.agent_runs import native_stream_scope
from arbora.api.domain.a2a.models import A2ATask, A2ATaskState
from arbora.api.invoke import OpError, invoke
from arbora.api.registry import Surface
from arbora.security.session import use_session

from .adapter import HostedACPAgent
from .carried_turn import CarriedTurn
from .central_connection import CentralConnection
from .folder_door import FolderDoor
from .session_policy import PrincipalContext
from .turns import Admission, Turn

logger = logging.getLogger(__name__)

#: What the person of a session does themselves; anything else goes through a run.
_OF_THE_PERSON = frozenset({"agents.tasks.cancel", "approvals.decide", "approvals.get"})
#: The log tells each end at once; this is for an end that another process wrote.
_LOOK_AGAIN_S = 5.0
#: How long an orderly end of this process waits until its folder runs have ended.
_ENDS_WITHIN_S = 5.0
_ENDED = frozenset(
    {
        A2ATaskState.COMPLETED,
        A2ATaskState.FAILED,
        A2ATaskState.CANCELED,
        A2ATaskState.REJECTED,
    }
)


def _committed_answer(task: dict[str, Any], receipt: Any) -> str:
    value = A2ATask.model_validate(task)
    if receipt is None or value.id != receipt.task_id:
        raise RuntimeError("Central ACP task identity unavailable")
    if value.metadata.get("arbora", {}).get("runId") != receipt.run_id:
        raise RuntimeError("Central ACP run identity unavailable")
    if value.status.state != A2ATaskState.COMPLETED:
        raise acp.RequestError(
            -32001,
            "Central task is not complete",
            {
                "task_id": value.id,
                "state": value.status.state,
                "reason": _reason_of(value),
            },
        )
    if not value.artifacts:
        raise acp.RequestError(
            -32001, "Committed answer unavailable", {"task_id": value.id}
        )
    # Only the owner-confirmed terminal answer, never intermediate
    # dependency-node messages or private native model events.
    answer = "\n".join(
        part.text for artifact in value.artifacts for part in artifact.parts
    )
    return answer


def _reason_of(value: A2ATask) -> str:
    """Why a run did not complete, as the task itself says it."""
    said = value.metadata.get("arbora", {}).get("errorCode")
    return str(said or "run_not_complete")


def _owns_runs(owner: Any, invocation: Any) -> bool:
    """Whether ``owner`` admits the runs of exactly this invocation, with its plan config."""
    planned = invocation.task_plan_config
    if owner is None or getattr(owner, "task_plan_config", None) != planned:
        return False
    bound = getattr(owner, "hosted_invocation", None)
    return bound is (None if planned is None else invocation)


class CentralACPFactory:
    """Own bounded invocation tasks, not an agent loop, history or admission.

    A pre-admission disconnect does not abandon the owner operation: its later
    admission callback cancels before execution. Until that settles, the task
    still consumes capacity. No automatic retries or continuation are offered.
    """

    def __init__(
        self,
        invocation: Any,
        *,
        trusted_roots: frozenset[str],
        max_operations: int = 64,
    ) -> None:
        if invocation is None:
            raise RuntimeError("The invocation of the host is required")
        if type(max_operations) is not int or max_operations < 1:
            raise ValueError("positive capacity required")
        required = ("agents.run", "agents.tasks.cancel", "agents.tasks.get")
        if any(invocation.services.registry.get(op) is None for op in required):
            raise RuntimeError("Governed task operations unavailable")
        service = getattr(invocation.services.runtime, "bindings", {}).get("a2a")
        owner = getattr(service, "authority", None)
        if not _owns_runs(owner, invocation):
            raise RuntimeError("Matching configured native task owner required")
        self.invocation: Any = invocation
        self.owner: Any = owner
        # A run in a folder of the server follows a plan of the engine. A run in the
        # folder of a person works alone, so it also starts where no plan is configured.
        self.roots = trusted_roots if invocation.task_plan_config else frozenset[str]()
        self.capacity = max_operations
        self.operations: set[asyncio.Task[Any]] = set()
        self.closing = False
        #: The folder runs that this process started and perhaps still works on.
        self.folder_runs: set[str] = set()
        self.folders = FolderDoor(
            owner,
            invocation.session_holders,
            getattr(invocation.services, "approvals", None),
        )

    def _start(self, operation: Any) -> asyncio.Task[Any]:
        if self.closing or len(self.operations) >= self.capacity:
            operation.close()
            raise RuntimeError("Central ACP capacity unavailable")
        task = asyncio.create_task(operation)
        self.operations.add(task)

        def finished(value: asyncio.Task[Any]) -> None:
            self.operations.discard(value)
            if not value.cancelled():
                value.exception()  # Consume failures without publishing private detail.

        task.add_done_callback(finished)
        return task

    async def __call__(
        self,
        principal: Callable[[], PrincipalContext | None],
        *,
        request: Any,
        authority: Any,
    ) -> HostedACPAgent:
        connection = CentralConnection(self, request.app.state.host.config, authority)
        connection.require_sign_in()
        await connection.admit(request, authority)
        return connection.agent(principal)

    async def run(self, current: Callable[[], Any], turn: Turn) -> None:
        """Start the run of one turn and show it until its end is committed."""
        session = current().session
        admission = Admission()
        with (
            use_session(session),
            native_stream_scope(
                session,
                None if turn.client is None else turn.observe,
                on_admitted=admission,
                protocol="acp",
                client=turn.client,
            ),
        ):
            operation = self._start(self._worked(turn, current, admission))
            waiting = asyncio.create_task(admission.arrived.wait())
            try:
                # Waiting on this set never cancels an in-flight admission.
                await asyncio.wait(
                    (operation, waiting), return_when=asyncio.FIRST_COMPLETED
                )
                answer = _committed_answer(await operation, admission.receipt)
                if turn.client is None:
                    current().session.ensure_authority_current()
                    await turn.observe(PartStartEvent(index=0, part=TextPart(answer)))
            except asyncio.CancelledError:
                admission.stop()
                await self._ended(operation, current, turn, admission)
                raise
            finally:
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)

    async def _ended(
        self,
        operation: asyncio.Task[Any],
        current: Callable[[], Any],
        turn: Turn,
        admission: Admission,
    ) -> None:
        """End the run of a turn, in the name of its person or for one who is away."""
        if turn.carried is not None and not turn.carried.ready:
            await self._stop_here(turn.carried)
        else:
            await self._stopped(operation, current, turn, admission)

    async def _stopped(
        self,
        operation: asyncio.Task[Any],
        current: Callable[[], Any],
        turn: Turn,
        admission: Admission,
    ) -> None:
        """Stop the run of a turn, or say that nobody knows whether it has stopped."""
        try:
            async with asyncio.timeout(5):
                task_id = await admission.task_id()
                caller = current()
                with use_session(caller.session):
                    await self._cancel(caller, task_id)
                if turn.client is None:
                    operation.cancel()
                # The run of a folder ends by itself after the stop, and until then its
                # client side stays bound to it.
                await asyncio.gather(operation, return_exceptions=True)
        except (Exception, asyncio.CancelledError):
            # An unfinished admission remains owned and bounded by the factory. Its
            # callback will request owner cancellation.
            logger.warning("central cancellation unconfirmed", exc_info=True)
            said = "Central cancellation outcome unknown"
            raise acp.RequestError(-32001, said, admission.unconfirmed()) from None

    async def _stop_here(self, carried: CarriedTurn) -> None:
        """End the run of a turn that nobody carries; its person asks from elsewhere."""
        await self.owner.runs.stops.stop(carried.item_id, wait_s=_ENDS_WITHIN_S)

    async def _worked(
        self,
        turn: Turn,
        current: Callable[[], Any],
        admission: Admission,
    ) -> dict[str, Any]:
        """Start the run and give its task when it has ended.

        No call of arbora may last as long as a turn in a folder can: a person reads each
        question. So that run is started, and its end is awaited here.
        """
        key = "acp-" + uuid4().hex
        waits = {} if turn.client is None else {"blocking": False}
        started = await invoke(
            "agents.run",
            {"message": turn.message(key), **waits},
            current(),
            Surface.HTTP,
            services=self.invocation.services,
            idempotency_key=key,
        )
        task = _task(started)
        if turn.client is None:
            return task
        assert turn.carried is not None
        self._note_run(admission.receipt.work_item_id)
        turn.carried.note_run(admission.receipt.work_item_id)
        return await self._end_of(admission.receipt, turn.carried)

    def _note_run(self, item_id: str) -> None:
        works_on = self.owner.runs.stops.works_on
        self.folder_runs = {*filter(works_on, self.folder_runs), item_id}

    def _works_on(self, carried: CarriedTurn) -> bool:
        return bool(self.owner.runs.stops.works_on(carried.item_id))

    async def _end_of(self, receipt: Any, carried: CarriedTurn) -> dict[str, Any]:
        """The task of a started run once its end is committed."""
        log = self.owner.events
        signal, works = log.subscribe(receipt.work_item_id), True
        try:
            while True:
                signal.clear()
                worked, works = works, self._works_on(carried)
                gone = not (worked or works)
                if (
                    task := await self._ended_task(receipt, carried, gone=gone)
                ) is not None:
                    return task
                await log.clock.wait(signal, _LOOK_AGAIN_S)
        finally:
            log.unsubscribe(receipt.work_item_id, signal)

    async def _ended_task(
        self, receipt: Any, carried: CarriedTurn, *, gone: bool
    ) -> dict[str, Any] | None:
        """The task when it has ended.

        Nobody may read it for a person who is away. Then the turn is over as soon as the
        run is ``gone``, and the person reads its answer in the history.
        """
        if carried.ready:
            task = await self._read(receipt, carried)
            if task is None or task.status.state not in _ENDED:
                return None
            return dict(task.model_dump(mode="json", by_alias=True))
        if gone:
            raise acp.RequestError(-32001, "The run ended while nobody was here")
        return None

    async def _read(self, receipt: Any, carried: CarriedTurn) -> Any:
        """The task as its person reads it; nothing when they left at this moment."""
        try:
            with use_session(carried.caller().session):
                task = await self.owner.get(receipt.task_id)
        except PermissionError:
            if carried.ready:
                raise
            return None
        if task is None:
            raise RuntimeError("Central ACP task is gone")
        return task

    async def asked_by_person(
        self, caller: Any, op: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """One operation as the person of the connection, outside of every run.

        A preview is accepted once: the person has just seen exactly this and chose it. So
        only the operations stand here that decide about a question of the session or end a
        run. Every rule of the operation still holds, also those about money.
        """
        _require_of_the_person(op)
        call = partial(
            invoke,
            op,
            params,
            caller,
            Surface.HTTP,
            services=self.invocation.services,
            idempotency_key="acp-person-" + uuid4().hex,
        )
        with use_session(caller.session):
            made = await call()
            if isinstance(made, OpError) and made.code == "CONFIRMATION_REQUIRED":
                made = await call(plan_ref=made.details.get("plan_ref"))
        return _answered(made)

    async def _cancel(self, caller: Any, task_id: str) -> None:
        for op in ("agents.tasks.cancel", "agents.tasks.get"):
            result = await invoke(
                op,
                {"task_id": task_id},
                caller,
                Surface.HTTP,
                services=self.invocation.services,
                idempotency_key="acp-cancel-" + task_id,
            )
            if not _cancelled(op, _task(result), task_id):
                raise RuntimeError("Central ACP cancellation unconfirmed")

    async def end_folder_runs(self) -> None:
        """Stop the folder runs of this process and wait until their end is stored.

        Their client side ends with this process. Without a stored end the engine holds
        each of them for its worker until the hold is over, and the person waits as long.
        """
        self.closing = True
        stops = self.owner.runs.stops
        ends = [stops.stop(run, wait_s=_ENDS_WITHIN_S) for run in self.folder_runs]
        ended = await asyncio.gather(*ends, return_exceptions=True)
        if open_runs := sum(one is not True for one in ended):
            logger.info("%d folder runs had ended or did not end in time", open_runs)

    async def aclose(self) -> None:
        self.closing = True
        tasks = tuple(self.operations)
        if tasks:
            # Carrier teardown requests governed cancellation first. Do not
            # cancel a pending admission coroutine: its submit thread may still
            # commit, and its receipt callback must remain able to settle it.
            _, pending = await asyncio.wait(tasks, timeout=5)
            if pending:
                raise RuntimeError("Central ACP shutdown outcome unknown")


def _require_of_the_person(op: str) -> None:
    if op not in _OF_THE_PERSON:
        raise PermissionError("Not an operation of a coding session")


def _cancelled(op: str, value: dict[str, Any], task_id: str) -> bool:
    """Whether one answer confirms the cancel: the A2A task, then its read-back record."""
    if op == "agents.tasks.cancel":
        return (
            value.get("id") == task_id
            and value.get("status", {}).get("state") == "canceled"
        )
    return (
        value.get("task_id") == task_id
        and value.get("state") == "failed"
        and value.get("error_code") == "CANCELLED"
    )


def _refused(refusal: OpError) -> acp.RequestError:
    """The refusal for the editor; one that waits for a confirmation says what helps.

    An editor can not send a plan back (ARBORA-OPS-R867.11).
    """
    said = "Central operation refused"
    if refusal.code == "CONFIRMATION_REQUIRED":
        said = (
            "Arbora asks for a confirmation here, and an editor can not give one. Ask "
            f"the administrator to name this editor's client in {PERSON_CLIENTS_SETTING}."
        )
    return acp.RequestError(
        -32001, said, {"reason": refusal.code, **_other_models(refusal)}
    )


def _other_models(refusal: OpError) -> dict[str, Any]:
    """The reason and the models to choose from, when the chosen one is not for them."""
    told = refusal.details
    if told.get("reason") != "model_not_available":
        return {}
    return {name: told[name] for name in ("reason", "allowed")}


def _answered(result: Any) -> dict[str, Any]:
    """The answer of an operation as it is, or its refusal."""
    if isinstance(result, OpError):
        raise _refused(result)
    return dict(result.value)


def _task(result: Any) -> dict[str, Any]:
    if isinstance(result, OpError):
        raise _refused(result)
    outer = getattr(result, "value", None)
    value = outer.get("value") if isinstance(outer, dict) else None
    if not isinstance(value, dict):
        raise RuntimeError("Central ACP task outcome unavailable")
    return value


def configure_central_acp(
    app: Any, invocation: Any, *, trusted_roots: frozenset[str]
) -> None:
    """Opt in through the trusted host; shared gateway owns route registration."""
    if getattr(app.state, "acp_agent_factory", None) is not None:
        raise RuntimeError("ACP host composition already configured")
    factory = CentralACPFactory(invocation, trusted_roots=trusted_roots)
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: Any):
        try:
            async with previous(application) as state:
                try:
                    yield state
                finally:
                    # While the services that store an end are still there.
                    await factory.end_folder_runs()
        finally:
            # Drain carrier/adapter cancellation before bounded observation of
            # remaining admissions. Never sever their settlement callbacks.
            await factory.aclose()

    app.state.acp_agent_factory = factory
    app.router.lifespan_context = lifespan
