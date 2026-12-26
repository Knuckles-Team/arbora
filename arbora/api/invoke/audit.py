"""Privacy-safe operation audit payloads."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Protocol

from arbora.access.call_words import learn_answer
from arbora.api.invoke.steps import RequestCaller
from arbora.core.call_secrets import hidden
from arbora.core.claims import params_digest
from arbora.core.connector_calls import connector_asked
from arbora.core.run_end import RUN_NOT_COMPLETED, run_end_details
from arbora.security.operation_result import OpError, OpResult

if TYPE_CHECKING:
    from arbora.api.invoke.open_calls import Called


def run_audit_event(
    run: Any,
    caller: RequestCaller,
    *,
    op: Any = None,
    params: Mapping[str, Any] | None = None,
    result_status: str = "ok",
    surface: str = "",
) -> dict[str, str]:
    """The one event of an orchestrated run (ARBORA-IDENTITY-R026.4).

    Keys: ``trace_id``, ``principal``, ``session_id``, ``run_id``, ``tenant``. A run that
    fails still emits its event with ``result_status``. The event holds no prompt text:
    only identifiers are read from the run.
    """
    from arbora.api.ops.agents import client_session_id

    body = run if isinstance(run, Mapping) else getattr(run, "__dict__", {}) or {}
    run_id = str(body.get("id") or body.get("run_id") or body.get("task_id") or "")
    status = body.get("status")
    state = getattr(status, "state", status)
    event = {
        "op": getattr(op, "id", "agents.run"),
        "trace_id": str(
            body.get("trace_id") or getattr(caller, "request_id", "") or run_id
        ),
        "principal": caller.principal,
        "session_id": client_session_id(caller),
        "run_id": run_id,
        "tenant": caller.tenant,
        "result_status": result_status
        if result_status != "ok"
        else str(getattr(state, "value", state) or result_status),
    }
    return {**_base_fields(surface, params, caller), **event}


def _base_fields(
    surface: str, params: Mapping[str, Any] | None, caller: RequestCaller
) -> dict[str, str]:
    """The base fields the engine audit writer binds: surface, params digest, request id."""
    if not surface:
        return {}
    return {
        "surface": surface,
        "plan_digest": params_digest(params or {}),
        "request_id": run_request_id(caller),
    }


def run_request_id(caller: RequestCaller) -> str:
    """The run event's own audit request id: a second entry beside the call's."""
    return f"{caller.request_id}:run"


def run_event_caller(caller: RequestCaller) -> RequestCaller:
    """The caller as it reserves and writes the run event."""
    from dataclasses import replace

    return replace(caller, request_id=run_request_id(caller))


@asynccontextmanager
async def recorded_effect(
    context: Any, op_id: str, params: Mapping[str, Any], evidence: Mapping[str, str]
) -> AsyncIterator[None]:
    """A second entry beside the call's, for whom or what an effect touched.

    It is reserved before the effect, so an effect that nobody can record does not
    happen. When the effect fails the reservation stays open, because part of the effect
    may have happened (ARBORA-OPS-R036.3).
    """
    from arbora.api.registry import AuditClass

    services = context.operation_services
    if services is None:
        yield
        return
    caller = run_event_caller(context.caller)
    event = {
        **evidence,
        **_base_fields(context.surface, params, context.caller),
        "op": op_id,
        "tenant": caller.tenant,
        "principal": caller.principal,
        "result_status": "OK",
    }
    event["audit_ref"] = await services.audit_preflight(event, AuditClass.EVENT, caller)
    yield
    await services.audit_write(event, AuditClass.EVENT, caller)


#: A call is cut off after this time in the process that makes it.
DISPATCH_TIMEOUT_SECONDS: Final = 320
#: After this time nobody waits for the call any more. It adds what the clocks of two hosts
#: may differ, and the time to write the outcome.
CALL_OVER_MS: Final = DISPATCH_TIMEOUT_SECONDS * 1000 + 60_000


class ReservationState(StrEnum):
    """What a durable effect reservation granted: a claim, a replay, or a refusal."""

    ACQUIRED = "acquired"
    PENDING = "pending"
    COMPLETED = "completed"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class EffectReservation:
    """Durable atomic claim; only acquired may dispatch. No local fallback."""

    reference: str
    state: ReservationState
    outcome: OpResult | OpError | None = None
    #: Another attempt had the entry before; what it did is known by its plan only.
    again: bool = False
    #: Until then, on the clock of the event loop, the attempt may use its plan.
    use_by: float | None = None


@dataclass(frozen=True, slots=True)
class EffectRow:
    """What the journal knows of one effect; without an outcome it did not end yet."""

    changed_at_ms: int
    outcome: OpResult | OpError | None = None


#: What a repeated connector call reads in place of its result.
RESULT_NOT_KEPT = MappingProxyType(
    {
        "already_done": True,
        "note": "This call already ran. Its result is not kept.",
    }
)


def _own_details(outcome: OpError) -> dict[str, Any]:
    """The closed words of arbora itself about a run that ended without a result."""
    if outcome.code != RUN_NOT_COMPLETED:
        return {}
    return run_end_details(outcome.details)


def _without_secrets(outcome: OpResult | OpError) -> OpResult | OpError:
    learn_answer(getattr(outcome, "value", None))
    shown = replace(outcome, details=hidden(outcome.details))
    if isinstance(shown, OpError):
        return shown
    return replace(shown, value=hidden(shown.value))


def kept_outcome(outcome: OpResult | OpError) -> OpResult | OpError:
    """What the effect journal stores of ``outcome`` (ARBORA-OPS-R918.28).

    A connector can answer with a secret and nothing declares that it did, so the journal
    keeps of an operation that asked a connector only that it ran and how it ended. Of
    another operation it keeps the result without the secrets that the call was given.
    """
    if not connector_asked():
        return _without_secrets(outcome)
    if isinstance(outcome, OpError):
        return replace(outcome, details=_own_details(outcome))
    return replace(outcome, value=dict(RESULT_NOT_KEPT), details={})


class EffectJournal(Protocol):
    """Owner port for durable deduplication, shared across transports/processes.

    reserve atomically binds a stable tenant/principal/op/idempotency key to
    the request/authority digest, returns completed outcomes for replays, and
    grants at most one acquisition. A changed binding conflicts, never acquires.
    Pending/uncertain effects never reacquire by ``reserve``. complete is fenced by the opaque
    acquisition reference, atomically persists an outcome, accepts identical
    completion retries, and rejects conflicting terminal outcomes. A completion
    failure or cancellation leaves the reservation pending for reconciliation.
    This is an existing durable effect owner's port, not a Arbora ledger.
    """

    async def reserve(
        self, key: str, binding: str, asked: Called | None = None
    ) -> EffectReservation:
        """``asked`` names the person, the tool and the plan of the call."""
        ...

    async def complete(self, reference: str, outcome: OpResult | OpError) -> None: ...

    async def lose(self, reference: str) -> None:
        """The answer of the call is lost; the entry stays without an outcome."""
        ...

    async def release(self, reference: str) -> None:
        """Nothing was sent and the plan is unused: the same call may acquire it again."""
        ...

    async def take_over(self, key: str, binding: str) -> EffectReservation:
        """Acquire a pending entry whose plan the caller has read as unused.

        One caller gets it, and only when the attempt before is over. Its plan is used
        once, so an attempt that still lives somewhere sends nothing beside it.
        """
        ...

    async def look(self, key: str) -> EffectRow | None:
        """The row under ``key`` as it is now; it acquires nothing."""
        ...
