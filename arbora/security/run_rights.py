"""The rights of work that runs on a person's behalf (ARBORA-IDENTITY-R004.1).

A plan, a process, an agent run and a run that arbora takes up again work for a person and
are not that person: none of them decides about an approval. So the session that they work
in loses each scope that decides one, and the roles that stand for these scopes, whatever
way the person signed in. A run also proposes shared knowledge, a skill or an access to
data and does not approve it. All other rights stay. The state of its own request a run reads by sending the held call again
with its ``plan_ref``: that needs no right over approvals.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from functools import wraps
from typing import Any

from .actor_context import use_actor
from .run_authority import RunCredentialLease
from .scope_registry import approver_groups, scope_classes
from .session import use_session

__all__ = [
    "deciding",
    "for_the_starter",
    "in_the_run_again",
    "run_session",
    "starts_for_the_run",
    "without_approvals",
]

#: The session of the run around the approved call that works here.
_AROUND: ContextVar[Any] = ContextVar("arbora_run_around_approved_call", default=None)

#: Rights of another class that decide what somebody else proposed.
_ALSO = frozenset({"catalog:access-decide", "knowledge:approve", "skills:review"})


def deciding() -> frozenset[str]:
    """The names that stand for a decision: the scopes and their built-in groups."""
    scopes = (name for name, kind in scope_classes().items() if kind == "approver")
    return frozenset(scopes) | _ALSO | frozenset(approver_groups().values())


def without_approvals(session: Any) -> Any:
    """``session`` for a run; the same object when it decides nothing anyway."""
    if session is None:
        return None
    names, actor = deciding(), session.actor
    roles = tuple(name for name in actor.roles if name not in names)
    groups = tuple(name for name in actor.groups if name not in names)
    scopes = session.scopes - names
    kept = (actor.roles, actor.groups, session.scopes)
    if kept == (roles, groups, scopes):
        return session
    narrowed = replace(actor, roles=roles, groups=groups)
    return replace(session, actor=narrowed, scopes=scopes)


@contextmanager
def run_session(session: Any) -> Iterator[Any]:
    """Bind the session of a run and yield it.

    Whatever the run calls asks for the bound session and refuses another one.
    """
    narrowed = without_approvals(session)
    if narrowed is None:
        yield None
        return
    with use_actor(narrowed.actor), use_session(narrowed):
        yield narrowed


def _own_lease(lease: Any) -> Any:
    """A lease that ends with one call and never later than ``lease`` of the run."""
    if not isinstance(lease, RunCredentialLease):
        return lease
    return RunCredentialLease(
        lease.expires_at, run_deadline=lease.run_deadline, run_ref=lease.run_ref
    )


@contextmanager
def for_the_starter(session: Any) -> Iterator[Any]:
    """The session of a run for one approved call, outside of the run's delegation.

    It holds what the starter held at the start, and each use asks whether the starter
    still holds it. The rights that a further run gets from it stay those of the
    delegation. It ends with the call: what goes on afterwards can not use it.
    """
    lease = _own_lease(session.actor.credential_lease)
    actor = replace(session.actor, credential_lease=lease)
    outside = replace(session, actor=actor, run_delegation="")
    around = _AROUND.set(session)
    try:
        with use_actor(actor), use_session(outside):
            yield outside
    finally:
        _AROUND.reset(around)
        if lease is not session.actor.credential_lease:
            lease.revoke("call_ended")


@contextmanager
def in_the_run_again() -> Iterator[Any]:
    """Bind the session of the run for what an approved call calls or starts further.

    A person approved one call. What it calls further, or leaves working behind it, was
    shown to nobody. Yields that session, or ``None`` outside of an approved call.
    """
    session = _AROUND.get()
    if session is None:
        yield None
        return
    around = _AROUND.set(None)
    try:
        with use_actor(session.actor), use_session(session):
            yield session
    finally:
        _AROUND.reset(around)


def starts_for_the_run[**P, R](
    start: Callable[P, Coroutine[Any, Any, R]],
) -> Callable[P, Coroutine[Any, Any, R]]:
    """A way to start a run; what an approved call starts belongs to the run around it.

    The started run goes on after the call, whose own session ends with it.
    """

    @wraps(start)
    async def started(*args: P.args, **kwargs: P.kwargs) -> R:
        with in_the_run_again():
            return await start(*args, **kwargs)

    return started
