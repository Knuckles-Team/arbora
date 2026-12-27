"""The agent-run delegation of an admitted A2A run (ARBORA-A2A-R001.2.2).

At admission Arbora records one ``agent_run`` delegation in the engine for the
verified caller: the run's id, the operation set the run may use, and the time when the
run must end. The WorkItem is submitted with ``metadata.delegation_id``
naming it. The engine holds the record, so a restart loses nothing and Arbora keeps
no credential. A revoked, expired or no-longer-held delegation makes the engine
refuse ``SubmitWorkItem`` and a named ``ClaimWorkItem`` with ``DELEGATION_INVALID``.

The record shape is engine ``main`` and the pinned release lacks it (PIN-LAG: remove
the guard after the re-pin that carries ``DelegationRecord.kind``, ``run_id`` and
``operations``). Until then recording refuses ``UNAVAILABLE`` naming the field.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from itertools import combinations
from types import MappingProxyType
from typing import Any

from arbora.core.a2a_errors import A2ADelegationUnavailable
from arbora.core.work_item_errors import WorkItemBackendUnavailable

logger = logging.getLogger(__name__)

__all__ = [
    "AGENT_RUN_KIND",
    "DELEGATION_INVALID",
    "DELEGATION_KEY",
    "DELEGATION_ENDED",
    "EngineRunDelegations",
    "ResolvedRunDelegation",
    "RunDelegationRefused",
    "delegation_refused",
    "engine_delegation_reader",
    "engine_process_reader",
    "engine_run_delegations",
    "engine_identity_sender",
    "carried_scopes",
    "claim_refused",
    "delegation_of_start",
    "passed_on",
    "resolve_run_delegation",
    "run_delegation_id",
]

AGENT_RUN_KIND = "agent_run"
#: The WorkItem metadata key that names the run's delegation.
DELEGATION_KEY = "delegation_id"
#: The engine's refusal of a revoked, expired or no-longer-held delegation.
DELEGATION_INVALID = "DELEGATION_INVALID"
#: The time of the delegation is over; nobody took it back.
DELEGATION_ENDED = "DELEGATION_ENDED"

#: Sends one engine ``Identity`` op for the verified caller and answers its reply.
IdentitySender = Callable[[Mapping[str, Any]], Awaitable[Any]]


#: Reads one delegation by id: the engine's ``DelegationState`` mapping, or ``None``
#: when the engine answers ``DELEGATION_UNKNOWN`` (a foreign tenant answers the same).
DelegationStateReader = Callable[[str], Awaitable[Mapping[str, Any] | None]]
_OWNER_NAMESPACE = "a2a-owner"


#: The engine refuses a delegation of a scope that the user's own roles do not grant.
EXCEEDS_GRANTS = "IDENTITY_DELEGATION_EXCEEDS_GRANTS"
#: The engine already holds a delegation of this id: an earlier try of the same admission.
COLLISION = "IDENTITY_COLLISION"
#: The engine refusals that mean the verified caller may not record a delegation.
_RECORD_REFUSALS = frozenset(
    {
        "IDENTITY_NOT_AUTHORIZED",
        "IDENTITY_NOT_INITIALIZED",
        "IDENTITY_INVALID",
        "ACCESS_DENIED",
        EXCEEDS_GRANTS,
        "IDENTITY_DELEGATION_NOT_SELF",
        "IDENTITY_DELEGATION_TENANT_MISMATCH",
        "IDENTITY_DELEGATION_TOO_LONG",
        # The store, or the caller's share of it, holds no further record.
        "IDENTITY_DELEGATION_SHARE_EXCEEDED",
        "IDENTITY_FULL",
        COLLISION,
    }
)


def _text(value: Any) -> str:
    """The wire text of an engine enum value, or of the text itself."""
    return str(getattr(value, "value", value))


def _refusal_reason(error: BaseException) -> str | None:
    """The closed code of an engine refusal to record a delegation, else ``None``."""
    code = str(getattr(error, "code", "") or "")
    return code if code in _RECORD_REFUSALS else None


#: What the person of a run reads for a reason that is not the general one.
_WHY: Mapping[str, str] = MappingProxyType({"ended": DELEGATION_ENDED})


class RunDelegationRefused(Exception):
    """The resumed run has no delegation held by its owner; it must end ``failed``.

    One code answers every refusal (absent, foreign, revoked, expired), so the
    outcome tells a caller nothing about which delegation exists.
    """

    code = DELEGATION_INVALID

    def __init__(self, reason: str) -> None:
        super().__init__(f"{DELEGATION_INVALID}: {reason}")
        #: The internal reason, for the host's own log; never sent to a client.
        self.reason = reason
        #: Why the run ends, as its own person reads it.
        self.why = _WHY.get(reason, "DELEGATION_REVOKED")


def claim_refused(known: str | None) -> RunDelegationRefused:
    """The engine's refusal of a claim; ``known`` is why the person may not go on."""
    refused = RunDelegationRefused("claim")
    refused.why = known or DELEGATION_INVALID
    return refused


@dataclass(frozen=True, slots=True)
class ResolvedRunDelegation:
    """The delegation a reclaimed run works under, proven to belong to its owner."""

    delegation_id: str
    principal: str
    operations: tuple[str, ...]
    expires_at_ms: int


def owner_ref_of(tenant: str, principal: str) -> str:
    """The durable owner reference the item stores for ``principal`` in ``tenant``."""
    from scion_sdk.privacy import persistence_reference

    return persistence_reference(
        "actor", principal, namespace=f"{_OWNER_NAMESPACE}:{tenant}"
    )


async def resolve_run_delegation(
    item: Mapping[str, Any],
    claim: Mapping[str, Any],
    *,
    read: DelegationStateReader | None,
    tenant: str,
) -> ResolvedRunDelegation:
    """Prove the claim's ``agent_run`` delegation belongs to the run's owner, or refuse.

    The delegation id comes from ``ClaimWorkItem`` (``delegation_id``), as the
    tool-task consumer takes ``authority_ref``. The record's principal must be the
    run's owner (the item's ``a2a_principal_ref``, the engine principal it was admitted
    under); a missing, foreign, revoked or expired delegation, or one for another run, refuses and the run ends ``failed``.
    """
    delegation_id = str(claim.get("delegation_id") or "")
    if not delegation_id or read is None:
        raise RunDelegationRefused("absent")
    try:
        state = await read(delegation_id)
    except Exception as exc:  # an unreadable record grants nothing
        raise RunDelegationRefused("unreadable") from exc
    if not isinstance(state, Mapping):
        raise RunDelegationRefused("absent")
    record = state.get("record")
    if not isinstance(record, Mapping):
        raise RunDelegationRefused("absent")
    metadata = item.get("metadata") or {}
    principal = str(record.get("principal") or "")
    delegator = claim.get("delegator_id")
    run_id = str(metadata.get("a2a_run_id") or "")
    task_id = str(item.get("work_item_id") or "").rsplit(":", 1)[-1]
    refusal = (
        "tenant"
        if record.get("tenant") != tenant
        else "kind"
        if str(getattr(record.get("kind"), "value", record.get("kind")))
        != AGENT_RUN_KIND
        else "run"
        if record.get("run_id") not in {run_id, task_id}
        else "owner"
        if not principal
        or not metadata.get("a2a_principal_ref")
        or owner_ref_of(tenant, principal) != metadata.get("a2a_principal_ref")
        or (delegator is not None and delegator != principal)
        else _standing_refusal(record, state)
    )
    if refusal:
        raise RunDelegationRefused(refusal)
    return ResolvedRunDelegation(
        delegation_id=delegation_id,
        principal=principal,
        operations=tuple(str(op) for op in record.get("operations") or ()),
        expires_at_ms=_ends_at_ms(record),
    )


def _standing_refusal(record: Mapping[str, Any], state: Mapping[str, Any]) -> str:
    """Why a run's own delegation gives no right any more; empty while it does."""
    standing = _text(state.get("standing"))
    if _ended(record, standing) == DELEGATION_ENDED:
        return "ended"
    holds = (
        standing == "active"
        and record.get("revoked_at") is None
        and state.get("principal_active") is True
        and state.get("holds_tool_scope") is True
    )
    return "" if holds else "standing"


def delegation_reason(
    state: Mapping[str, Any] | None, *, tenant: str, run_id: str, principal: str
) -> str | None:
    """Why a run may not go on under its delegation, or ``None`` (ARBORA-IDENTITY-R029.6).

    The person comes before the right, because the engine answers no right for a disabled
    person. A record of another run, tenant or person counts as none.
    """
    record = (state or {}).get("record")
    if state is None or not isinstance(record, Mapping):
        return "DELEGATION_REVOKED"
    own = (principal, tenant, run_id, AGENT_RUN_KIND)
    if (
        record.get("principal"),
        record.get("tenant"),
        record.get("run_id"),
        _text(record.get("kind")),
    ) != own:
        return "DELEGATION_REVOKED"
    if state.get("principal_active") is not True:
        return "PERSON_DISABLED"
    if ended := _ended(record, _text(state.get("standing"))):
        return ended
    return None if state.get("holds_tool_scope") is True else "RIGHT_LOST"


def _ends_at_ms(record: Mapping[str, Any]) -> int:
    """When the delegation ends; a record without a time has ended."""
    return int(record.get("expires_at") or 0)


def _ended(record: Mapping[str, Any], standing: str) -> str | None:
    """Whether the delegation was taken back, or its time is over."""
    if record.get("revoked_at") is None and standing in ("active", "expired"):
        return DELEGATION_ENDED if standing == "expired" else None
    return "DELEGATION_REVOKED"


#: The wait before a failed question about the person of a run is asked again.
_ASK_AGAIN_SECONDS = 1.0


def _asked_twice(question: Callable[[], Awaitable[Any]], sleep: Any) -> Any:
    """The answer to ``question``; one that fails is asked again after a short wait."""
    from arbora.epistemic import run_blocking

    try:
        return run_blocking(question)
    except Exception:
        logger.info("the person of a run is asked for once more", exc_info=True)
        sleep(_ASK_AGAIN_SECONDS)
        return run_blocking(question)


async def _no_sessions_ended(_principal: str) -> bool:
    """A host without a directory of people ends no sessions."""
    return False


def run_standing(
    read: DelegationStateReader | None,
    *,
    tenant: str,
    run_id: str,
    sessions_ended: Callable[[str], Awaitable[bool]] = _no_sessions_ended,
    sleep: Callable[[float], None] = time.sleep,
) -> Callable[[str], str | None]:
    """Ask the engine now whether the person of a run may go on; no answer means no.

    A read that fails is repeated once after a short wait, so one lost answer does not
    end a long run. The caller runs it on a worker thread. ``sessions_ended`` says whether
    an administrator ended all sessions of the person since the run began.
    """

    def reason_now(reader: DelegationStateReader, principal: str) -> str | None:
        state = _asked_twice(lambda: reader(run_delegation_id(run_id)), sleep)
        ended = _asked_twice(lambda: sessions_ended(principal), sleep)
        reason = delegation_reason(
            state, tenant=tenant, run_id=run_id, principal=principal
        )
        # The end of the sessions takes the delegation back, so it is the reason of that.
        by_end = ended and reason in (None, "DELEGATION_REVOKED")
        return "SESSIONS_ENDED" if by_end else reason

    def ask(principal: str) -> str | None:
        if read is None:
            return "STANDING_UNAVAILABLE"
        try:
            return reason_now(read, principal)
        except Exception:
            logger.warning("the person of a run could not be checked", exc_info=True)
            return "STANDING_UNAVAILABLE"

    return ask


async def delegation_of_start(
    read: DelegationStateReader | None, *, tenant: str, task_id: str
) -> ResolvedRunDelegation:
    """The delegation that the admission of a run recorded, or refuse to begin it.

    Without it the requests of the run would hold every right of the person, and nobody
    would see it. So a missing record, or a host that can not read one, ends the run.
    """
    from .run_worker import RunWorkerRefused

    state = None
    if read is not None:
        try:
            state = await read(run_delegation_id(task_id))
        except Exception:
            logger.warning("the delegation of a run was not read", exc_info=True)
    record = (state or {}).get("record")
    whole = isinstance(record, Mapping) and (
        record.get("tenant"),
        record.get("run_id"),
        _text(record.get("kind")),
    ) == (tenant, task_id, AGENT_RUN_KIND)
    if not whole or not isinstance(record, Mapping):
        raise RunWorkerRefused(DELEGATION_INVALID)
    return ResolvedRunDelegation(
        delegation_id=run_delegation_id(task_id),
        principal=str(record.get("principal") or ""),
        operations=tuple(str(name) for name in record.get("operations") or ()),
        expires_at_ms=_ends_at_ms(record),
    )


def passed_on(session: Any) -> Any:
    """``session`` with the rights that it may give to a run which it starts.

    A run gives at most those of its own delegation. The engine adds the bound of the
    person: it takes no record with a right that the person does not hold now.
    """
    if not session.run_operations:
        return session
    return replace(session, scopes=session.run_operations)


def passed_on_rights(session: Any, tools: Sequence[str]) -> dict[str, Any]:
    """What the record of a run names, which ``session`` starts with ``tools``.

    Scopes, never operation ids: what a run needs and the scopes of its tools that the
    token carries. The engine bounds them by the role of the person.
    """
    giver = passed_on(session)
    return {
        "operations": needed_scopes(giver),
        "optional": offered_tool_scopes(giver, tools),
        "carried": carried_scopes(giver),
        "within": granted_scopes(giver),
    }


async def delegation_of_work(
    read: DelegationStateReader | None, session: Any, task_id: str
) -> ResolvedRunDelegation | None:
    """The delegation of the admission, or refuse.

    There is none where nobody signs in, nor with an engine that takes none in a request of
    the person.
    """
    from arbora.pin_lag.medulla import own_delegation_served
    from arbora.security.anonymous import admitted_actor

    if not own_delegation_served() or admitted_actor(session.actor):
        return None
    return await delegation_of_start(read, tenant=str(session.tenant), task_id=task_id)


def carried_scopes(session: Any) -> tuple[str, ...]:
    """The single rights of the starter that a run carries (ARBORA-A2A-R001.2.2.5)."""
    from arbora.pin_lag.medulla import own_delegation_served
    from arbora.security.run_carried import carried

    # Any other engine never sees them: the requests of a run name no delegation there.
    return tuple(sorted(carried(session.scopes))) if own_delegation_served() else ()


def needed_scopes(session: Any) -> tuple[str, ...]:
    """The scopes every run needs; refuse a token without one, and name it.

    A run may change shared data only when its caller may. That right contains the ones to
    the caller's own tasks, as at the engine.
    """
    from arbora.core.agent_names import RUN_REQUIRED_SCOPES, SHARED_WRITE_SCOPE
    from arbora.security.session import ScopeError

    missing = []
    for scope in sorted(RUN_REQUIRED_SCOPES):
        try:
            session.require_scope(scope)
        except ScopeError:
            missing.append(scope)
    if missing:
        raise A2ADelegationUnavailable(EXCEEDS_GRANTS, missing)
    with suppress(ScopeError):
        session.require_scope(SHARED_WRITE_SCOPE)
        return ("kg:read", SHARED_WRITE_SCOPE)
    return tuple(sorted(RUN_REQUIRED_SCOPES))


def granted_scopes(session: Any) -> frozenset[str]:
    """What the token grants: its scopes, and the run's scopes that a wider one covers."""
    from arbora.core.agent_names import RUN_REQUIRED_SCOPES, SHARED_WRITE_SCOPE
    from arbora.security.session import ScopeError

    covered = set(session.scopes)
    for scope in (*RUN_REQUIRED_SCOPES, SHARED_WRITE_SCOPE):
        with suppress(ScopeError):
            session.require_scope(scope)
            covered.add(scope)
    return frozenset(covered)


def offered_tool_scopes(session: Any, tools: Sequence[str]) -> tuple[str, ...]:
    """The scopes of the agent's tools that the token carries; the run works without them."""
    from arbora.core.agent_names import TOOL_REQUIRED_SCOPES

    wanted: set[str] = set()
    for tool in tools:
        wanted |= TOOL_REQUIRED_SCOPES.get(tool, frozenset())
    return tuple(sorted(wanted & set(session.scopes)))


def _agent_part(agent: str) -> dict[str, str]:
    """The agent of the run for its record, where the engine keeps it."""
    from arbora.pin_lag.medulla import own_delegation_served

    named = engine_agent_name(agent)
    return {"agent": named} if named and own_delegation_served() else {}


#: What the engine takes in the name of an agent, and how a character outside it is written.
_OUTSIDE = re.compile(r"[^a-z0-9._:-]")
_WRITTEN = re.compile(r":[0-9a-f]+:")


def engine_agent_name(agent: str) -> str:
    """The id of an agent as the engine keeps it with a run.

    The id of a connector's agent has a ``/``, which the engine refuses there. Such a
    character is written as its number between colons, so two agents never share a name.
    """
    plain = agent
    if _WRITTEN.search(agent):
        plain = agent.replace(":", ":3a:")
    return _OUTSIDE.sub(lambda found: f":{ord(found[0]):x}:", plain)


def _asked_in_turn(
    needed: Sequence[str], optional: Sequence[str], carried: Sequence[str]
) -> Iterator[tuple[str, ...]]:
    """What is asked for: everything, then ``needed`` with less and less besides."""
    if carried:
        yield (*needed, *optional, *carried)
    for extra in _widest_first(optional):
        yield (*needed, *extra)


def _widest_first(optional: Sequence[str]) -> Iterator[tuple[str, ...]]:
    """Every subset of ``optional``, the largest first and the empty one last."""
    for size in range(len(optional), -1, -1):
        yield from combinations(optional, size)


def run_delegation_id(task_id: str) -> str:
    """The delegation id of a run: one per task, so a retried admission finds it."""
    return f"a2a-run:{task_id}"


def delegation_refused(error: BaseException) -> bool:
    """Whether the engine refused with ``DELEGATION_INVALID``."""
    return getattr(error, "code", None) == DELEGATION_INVALID or str(error).startswith(
        DELEGATION_INVALID
    )


#: The engine user a delegation is recorded as, for the task that sets it: the request is
#: then authenticated as that user's own session, never as the host's process identity.
ACTING_USER: ContextVar[Mapping[str, Any] | None] = ContextVar(
    "arbora_acting_user", default=None
)


class EngineRunDelegations:
    """Record agent-run delegations through the engine ``Identity`` delegation family."""

    def __init__(
        self,
        send: IdentitySender,
        *,
        read: DelegationStateReader | None = None,
    ) -> None:
        self._send = send
        self._read = read

    async def record(
        self,
        *,
        tenant: str,
        principal: str,
        task_id: str,
        run_id: str,
        operations: Sequence[str],
        ends_at: int,
        optional: Sequence[str] = (),
        carried: Sequence[str] = (),
        within: Collection[str] = (),
        agent: str = "",
        acting_as: Mapping[str, Any] | None = None,
    ) -> str:
        """Record the run's delegation and answer its id; refuse on the pinned release.

        ``ends_at`` is when the run must end, in seconds.

        The delegation holds every scope of ``operations`` and as many of ``optional`` as
        the user's engine roles grant. Only the engine knows those roles and it stores
        nothing it refuses, so the widest set is asked first. When the needed scopes
        alone exceed the roles, the refusal names them.

        ``carried`` are the single rights of the starter that a run may have. They are
        recorded together or, when the engine does not grant them all, not at all. ``agent``
        names the agent of the run, where the engine keeps it.

        An earlier try of the same admission may have recorded the delegation and then
        stopped. That record is used when it is this run's own, still active, and holds
        no scope outside ``within``, the scopes the present token grants.

        ``acting_as`` is the verified context of the delegating engine user: the engine
        accepts the record only from that user (it delegates the scopes it holds).
        """
        if not operations:
            raise ValueError("an agent-run delegation names at least one operation")
        delegation_id = run_delegation_id(task_id)
        run = (delegation_id, tenant, principal, run_id)
        sets = _asked_in_turn(operations, optional, carried)
        token = ACTING_USER.set(acting_as)
        try:
            await self._record_or_reuse(
                (*run, agent), operations, sets, frozenset(within), ends_at
            )
        finally:
            ACTING_USER.reset(token)
        return delegation_id

    async def _record_or_reuse(
        self,
        run: tuple[str, ...],
        operations: Sequence[str],
        sets: Iterator[tuple[str, ...]],
        within: frozenset[str],
        ends_at: int,
    ) -> None:
        """Record the run's delegation, or accept the one an earlier try recorded."""
        try:
            await self._record_widest(run, operations, sets, ends_at)
        except A2ADelegationUnavailable as refusal:
            if refusal.reason != COLLISION or not await self._is_recorded(run, within):
                raise

    async def _is_recorded(self, run: tuple[str, ...], held: frozenset[str]) -> bool:
        """Whether the engine's record is this run's own and usable by this token."""
        if self._read is None:
            return False
        delegation_id, tenant, principal, run_id, _agent = run
        try:
            state = await self._read(delegation_id)
        except Exception:  # a record that can not be read proves nothing
            logger.warning("an earlier delegation could not be read", exc_info=True)
            return False
        record = (state or {}).get("record") or {}
        facts = (
            record.get("tenant"),
            record.get("principal"),
            record.get("run_id"),
            _text(record.get("kind")),
            _text((state or {}).get("standing")),
        )
        operations = set(record.get("operations") or ())
        return (
            facts == (tenant, principal, run_id, AGENT_RUN_KIND, "active")
            and record.get("revoked_at") is None
            and bool(operations)
            and operations <= held
        )

    async def _record_widest(
        self,
        run: tuple[str, ...],
        operations: Sequence[str],
        sets: Iterator[tuple[str, ...]],
        ends_at: int,
    ) -> None:
        """Record the widest set of scopes the engine grants, never less than ``operations``."""
        for asked in sets:
            code = await self._attempt(*run, asked, ends_at)
            if code is None:
                return
            if code != EXCEEDS_GRANTS:
                raise A2ADelegationUnavailable(code)
        raise A2ADelegationUnavailable(EXCEEDS_GRANTS, operations)

    async def _attempt(self, *record: Any) -> str | None:
        """Record once: ``None`` when stored, else the engine's closed refusal code."""
        try:
            await self._record(*record)
        except Exception as error:
            code = _refusal_reason(error)
            if code is None:
                raise
            return code
        return None

    async def _record(
        self,
        delegation_id: str,
        tenant: str,
        principal: str,
        run_id: str,
        agent: str,
        operations: Sequence[str],
        ends_at: int,
    ) -> None:
        await self._send(
            {
                "family": "delegation",
                "op": "record",
                "request": {
                    "work_item_id": delegation_id,
                    "record": {
                        "tenant": tenant,
                        "principal": principal,
                        "tool": "",
                        "kind": AGENT_RUN_KIND,
                        "run_id": run_id,
                        **_agent_part(agent),
                        "operations": sorted(set(operations)),
                        "expires_at": ends_at * 1000,
                    },
                },
            }
        )


def _client_and_graph(engine_provider: Callable[[], Any]) -> tuple[Any, str]:
    """The verified session's engine client and the graph the identity ops address."""
    from arbora import work_items
    from arbora.semantic_provisioning import CONTROL_GRAPH

    engine = engine_provider()
    if engine is None:
        raise RuntimeError("Arbora task authority is unavailable")
    routed = getattr(engine, "_session_client", None)
    client = routed() if callable(routed) else engine
    try:
        graph = work_items.native_owner_graph(
            getattr(engine, "_work_item_engine", engine)
        )
    except WorkItemBackendUnavailable:
        graph = CONTROL_GRAPH
    return client, graph


@contextmanager
def _client_as(client: Any, claims: Mapping[str, Any]) -> Iterator[Any]:
    """``client`` for requests under ``claims`` instead of the session's own.

    A routed view is no transport: it resolves its claims when it sends, so it answers a
    view under ``claims``. A raw client is bound through its own carrier.
    """
    from arbora.security.anonymous import client_scope
    from arbora.security.session import SessionRouted

    if isinstance(client, SessionRouted):
        yield client.under(claims)
        return
    with client_scope(client, claims):
        yield client


def engine_identity_sender(engine_provider: Callable[[], Any]) -> IdentitySender:
    """Send one ``Identity`` op through the engine client of the verified session."""

    async def send(op: Mapping[str, Any]) -> Any:
        from medulla.generated.security import decode_identity, send_identity

        client, graph = _client_and_graph(engine_provider)
        acting = ACTING_USER.get()
        if acting is None:
            answer = await send_identity(client, {"op": dict(op)}, graph)
        else:
            with _client_as(client, dict(acting)) as user:
                answer = await send_identity(user, {"op": dict(op)}, graph)
        return decode_identity(answer)

    return send


def engine_run_delegations(
    engine_provider: Callable[[], Any], *, read: DelegationStateReader | None = None
) -> EngineRunDelegations:
    """The delegation recorder over the engine's agent-run delegation kind."""
    return EngineRunDelegations(engine_identity_sender(engine_provider), read=read)


def engine_process_reader(
    engine_provider: Callable[[], Any], broker: Any
) -> DelegationStateReader | None:
    """Read one delegation as the host's process: a caller's token has no right to it."""
    if broker is None:
        return None

    async def read(delegation_id: str) -> Mapping[str, Any] | None:
        client, graph = _client_and_graph(engine_provider)
        with _client_as(client, broker.process_claims()) as process:
            return await _delegation_state(process, graph, delegation_id)

    return read


def engine_delegation_reader(
    engine_provider: Callable[[], Any],
) -> DelegationStateReader:
    """Read one delegation (``GetDelegationRecord``) as the verified session of the host."""

    async def read(delegation_id: str) -> Mapping[str, Any] | None:
        return await _delegation_state(
            *_client_and_graph(engine_provider), delegation_id
        )

    return read


async def _delegation_state(
    client: Any, graph: str, delegation_id: str
) -> Mapping[str, Any] | None:
    from medulla.generated.security import (
        decode_get_delegation_record,
        send_get_delegation_record,
    )

    try:
        answer = await send_get_delegation_record(
            client, {"work_item_id": delegation_id}, graph
        )
    except Exception as exc:  # DELEGATION_UNKNOWN is an absent record
        if getattr(exc, "code", None) == "DELEGATION_UNKNOWN":
            return None
        raise
    state = decode_get_delegation_record(answer)
    dump = getattr(state, "model_dump", None)
    return dump(mode="json") if callable(dump) else state
