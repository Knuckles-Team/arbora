"""A call that a person approved is carried out for the starter (ARBORA-A2A-R001.2.2.6).

A run holds at the engine only what its delegation names. A call that needs more waits for a
person. After the yes the held plan is used, once, and exactly this call then works with the
rights that the starter of the run holds now, outside of the delegation. The rights of the
person who said yes are lent to nobody.

It holds after the plan was used and only for the approval that a person gave for this plan.
A bypass, a standing authorization, a read and a payment change nothing here, and a run that
the call starts gets no more than the run around it has.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from typing import Any

from arbora.access.approval_refusal import ApprovalRefusal
from arbora.api.invoke.inner_calls import is_payment
from arbora.api.invoke.pipeline_authority import gate_of_plan
from arbora.api.invoke.plan import bind_plan
from arbora.api.registry import Effect
from arbora.core.bypass_answers import note_approval
from arbora.core.claims import freeze_claims
from arbora.security.operation_result import OpError
from arbora.security.run_rights import for_the_starter, in_the_run_again

__all__ = ["ApprovalNotRead", "as_the_run", "carried_out", "sent_as_approved"]

logger = logging.getLogger(__name__)


class ApprovalNotRead(Exception):
    """The plan is used and nobody could read who said yes, so nothing was sent."""

    reason = "the approval could not be read again, so nothing was done; ask again"


def _in_delegation(call: Any) -> bool:
    """Whether the call comes from a run whose requests name its delegation."""
    return bool(getattr(call.caller.session, "run_delegation", ""))


async def _approver(call: Any) -> str:
    """The person whose yes this used plan has; empty when nobody's counts here."""
    if (
        call.plan_ref is None
        or call.op.effect is Effect.READ
        or not _in_delegation(call)
    ):
        return ""
    digest = call.services.registry.digest
    binding = bind_plan(call.op, call.arguments, call.caller, digest, call.inner)
    if is_payment(binding.as_grant()):
        return ""
    gate = await gate_of_plan(call.op, call.arguments, call.services, binding)
    if gate is None:
        return ""
    try:
        # Without a session no bypass is asked, so this is the yes of a person.
        approved = await call.services.plans.approval_of(call.plan_ref, binding, gate)
    except ApprovalRefusal:
        logger.info("a used plan has no approval of a person", exc_info=True)
        return ""
    except Exception as fault:
        logger.warning("the approval of a used plan was not read", exc_info=True)
        raise ApprovalNotRead from fault
    return str(approved.person) if approved.way == "person" else ""


def _claims(session: Any) -> Mapping[str, Any]:
    claims: Mapping[str, Any] = freeze_claims(session.engine_verified_context())
    return claims


@asynccontextmanager
async def carried_out(call: Any) -> AsyncIterator[Any]:
    """``call`` as it is dispatched: for the starter after a yes, else unchanged."""
    person = await _approver(call)
    if not person:
        yield call
        return
    note_approval(person)
    with for_the_starter(call.caller.session) as session:
        caller = replace(call.caller, session=session, engine_claims=_claims(session))
        yield replace(call, caller=caller)


async def sent_as_approved(
    call: Any, send: Callable[[Any, str], Awaitable[Any]], audit_ref: str
) -> Any:
    """``send`` the call, for the starter of the run when a person approved it."""
    try:
        async with carried_out(call) as sent:
            return await send(sent, audit_ref)
    except ApprovalNotRead as unread:
        return OpError("UNAVAILABLE", {"reason": unread.reason})


def _of_the_run(caller: Any, session: Any) -> Any:
    """The caller of an approved call as the caller that the run around it is."""
    return replace(caller, session=session, engine_claims=_claims(session))


def _is_the_starters(caller: Any, session: Any) -> bool:
    """Whether ``caller`` works for the starter of the run, outside its delegation."""
    theirs = getattr(caller, "session", None)
    if theirs is None or getattr(theirs, "run_delegation", None):
        return False
    return bool(theirs.actor.actor_id == session.actor.actor_id)


@contextmanager
def as_the_run(caller: Any, nested: Any) -> Iterator[Any]:
    """``caller`` for one call; a call made by an approved call is the run's own again.

    Only the inner call that the same approval names keeps the rights of the starter; the
    pipeline compares the two.
    """
    if getattr(nested, "approved", None) is not None:
        yield caller
        return
    with in_the_run_again() as session:
        again = session is not None and _is_the_starters(caller, session)
        yield _of_the_run(caller, session) if again else caller
