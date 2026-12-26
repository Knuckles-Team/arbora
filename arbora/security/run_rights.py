"""The rights of work that runs on a person's behalf (ARBORA-IDENTITY-R004.1).

A plan, a process, an agent run and a run that arbora takes up again work for a person and
are not that person: none of them decides about an approval. So the session that they work
in loses each scope that decides one, and the roles that stand for these scopes, whatever
way the person signed in. A run also proposes shared knowledge, a skill or an access to
data and does not approve it. All other rights stay. The state of its own request a run reads by sending the held call again
with its ``plan_ref``: that needs no right over approvals.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

from .actor_context import use_actor
from .scope_registry import approver_groups, scope_classes
from .session import use_session

__all__ = ["deciding", "run_session", "without_approvals"]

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
