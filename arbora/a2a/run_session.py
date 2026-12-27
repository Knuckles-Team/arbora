"""The session that an agent run works in, from its first step to its last (ARBORA-A2A-R001.2.2.1).

A person's access token starts a run and is not needed after that. The run works under the
``agent_run`` delegation that arbora recorded in the engine at its start. Before each model
request, tool call and operation the engine is asked for that delegation
(``run_standing``), so a disabled person, a withdrawn delegation, a lost right or the end
of its time refuses the next one. The end of the token, or a sign-out on a device, ends
nothing.

The session names the person and holds nothing of the token. Its lease ends with the run.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

from arbora.core.settings import RuntimeConfig
from arbora.pin_lag.medulla import own_delegation_served
from arbora.security.actor_context import (
    ActorContext,
    ActorType,
    SessionUse,
    use_actor,
)
from arbora.security.person_reading import PresentRights, held_by
from arbora.security.run_authority import RunCredentialLease, run_renewal_policy
from arbora.security.run_rights import deciding
from arbora.security.session import use_session
from arbora.security.token_rights import role_names

__all__ = [
    "RightsOf",
    "owner_session",
    "run_ends_at",
    "run_seconds",
    "works_in",
    "working_session",
]

#: What a person may do now, by the id of the person.
RightsOf = Callable[[str], Awaitable[Iterable[str]]]

#: The engine takes no delegation for longer than a day.
_LONGEST_S = 24 * 3600 - 60
#: After the end of its delegation a run may still wait for its person, and its own end has
#: to be stored. The delegation decides about its work, never this time.
_AFTER_END_S = 24 * 3600


def run_seconds(config: RuntimeConfig) -> int:
    """How long the delegation of a run lasts: the bound that the operator set."""
    from arbora.core.run_bounds import configured

    bound = configured(config).open_seconds or run_renewal_policy().max_run_seconds
    return max(1, min(int(bound), _LONGEST_S))


def run_ends_at(session: Any, *, now: float, seconds: float) -> int:
    """When a run that ``session`` starts must end; a run in a run ends with the outer one."""
    ends = int(now + seconds)
    lease = session.actor.credential_lease
    return min(ends, lease.run_deadline) if _is_run_lease(lease) else ends


def _is_run_lease(lease: Any) -> bool:
    return isinstance(lease, RunCredentialLease)


def _rests_on_a_token(actor: Any) -> bool:
    """Whether the authority ends with a credential that the caller presented.

    The process renews its own, and the one local person has none.
    """
    if not actor.authenticated:
        return False
    lease = actor.credential_lease
    return _is_run_lease(lease) or (
        lease is None and actor.credential_expires_at is not None
    )


def _as_run(actor: Any) -> Any:
    """``actor`` in a run. What was no request before stays what it was (ARBORA-OPS-R918.80)."""
    if actor.used_by is not SessionUse.REQUEST:
        return actor
    return replace(actor, used_by=SessionUse.RUN)


def _held_by_run(actor: Any, *, run_id: str, ends_at: int) -> Any:
    """``actor`` with the lease of the run in place of the credential."""
    until = ends_at + _AFTER_END_S
    lease = RunCredentialLease(until, run_deadline=ends_at, run_ref=run_id)
    return replace(actor, credential_expires_at=until, credential_lease=lease)


def _served(delegation: Any) -> Any:
    """``delegation`` where the engine takes it in a request of the person, else ``None``."""
    return delegation if own_delegation_served() else None


def _under(session: Any, delegation: Any) -> Any:
    """``session`` under ``delegation``: the engine gets its id and its rights from it."""
    if delegation is None:
        return replace(session, run_delegation="", run_operations=frozenset())
    return replace(
        session,
        run_delegation=delegation.delegation_id,
        run_operations=frozenset(delegation.operations),
    )


def working_session(
    session: Any,
    *,
    run_id: str,
    ends_at: int,
    rights_of: RightsOf,
    delegation: Any = None,
) -> Any:
    """``session`` for the whole run: the same person and rights, without the token.

    What the person may do is asked by the person's id. The question of the door would ask
    for the sign-in, and that may end while the run goes on. Each request to the engine
    names the ``delegation`` of the run and holds its rights alone; there is none where
    nobody signs in.
    """
    session = _under(session, delegation)
    actor = _as_run(session.actor)
    if not _rests_on_a_token(actor):
        return session.with_actor(actor)
    held = _held_by_run(actor, run_id=run_id, ends_at=ends_at)
    if actor.present_rights is not None:

        async def now() -> Iterable[str]:
            return await rights_of(actor.person_id)

        rights = actor.present_rights.asked_by(now, without=deciding())
        held = replace(held, present_rights=rights)
    return session.with_actor(held)


def owner_session(
    host: Any,
    delegation: Any,
    person: Any,
    *,
    run_id: str,
    ends_at: int,
    rights_of: RightsOf,
) -> Any:
    """The session of a run that arbora takes up again: its owner, bounded by the delegation.

    ``person`` is the owner as the engine's directory knows them now, ``None`` for a
    service. Nothing of the host's own rights is in it.
    """
    held = tuple(sorted(delegation.operations))
    names: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    present = None
    if person is not None:
        held = tuple(name for name in held if name in person.scopes)
        names, groups = role_names(person.roles), tuple(person.groups)

        async def now() -> Iterable[str]:
            return await rights_of(delegation.principal)

        present = PresentRights(held_by((*names, *held), groups), now)
    owner = ActorContext(
        actor_id=delegation.principal,
        actor_type=ActorType.AUTOMATED_SERVICE if person is None else ActorType.HUMAN,
        roles=(*names, *held),
        groups=groups,
        present_rights=present,
        tenant_id=str(host.tenant),
        authenticated=True,
        person_id="" if person is None else delegation.principal,
        verified_service=person is None,
        # The stored delegation says that this run acts for its person.
        delegated=person is not None,
        used_by=SessionUse.TAKEN_UP,
    )
    own = replace(
        host,
        actor=_held_by_run(owner, run_id=run_id, ends_at=ends_at),
        scopes=frozenset(held),
    )
    return _under(own, _served(replace(delegation, operations=held)))


def _close(own: Any, given: Any) -> None:
    """End the lease that a run made for itself."""
    if own is not None and own is not given:
        own.revoke("run_ended")


@contextmanager
def works_in(session: Any, given: Any) -> Iterator[Any]:
    """Bind the run's own ``session``, and close its lease when the run has ended.

    A run that keeps the lease of the session it was ``given``, or has none, closes nothing.
    """
    try:
        with use_actor(session.actor), use_session(session):
            yield session
    finally:
        _close(session.actor.credential_lease, given.actor.credential_lease)
