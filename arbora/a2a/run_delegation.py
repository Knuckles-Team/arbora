"""The agent-run delegation of an admitted A2A run (ARBORA-A2A-R001.2.2).

At admission Arbora records one ``agent_run`` delegation in the engine for the
verified caller: the run's id, the operation set the run may use, and an expiry at
the item's lease horizon. The WorkItem is submitted with ``metadata.delegation_id``
naming it. The engine holds the record, so a restart loses nothing and Arbora keeps
no credential. A revoked, expired or no-longer-held delegation makes the engine
refuse ``SubmitWorkItem`` and a named ``ClaimWorkItem`` with ``DELEGATION_INVALID``.

The record shape is engine ``main`` and the pinned release lacks it (PIN-LAG: remove
the guard after the re-pin that carries ``DelegationRecord.kind``, ``run_id`` and
``operations``). Until then recording refuses ``UNAVAILABLE`` naming the field.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from arbora.core.a2a_errors import A2ADelegationUnavailable
from arbora.core.work_item_errors import WorkItemBackendUnavailable

logger = logging.getLogger(__name__)

#: The service-only host scope that lets a host act under an engine delegation
#: (MEDULLA-IDENTITY-R744).
DELEGATE_SCOPE = "identity:delegate"

__all__ = [
    "AGENT_RUN_KIND",
    "DELEGATION_INVALID",
    "DELEGATION_KEY",
    "EngineRunDelegations",
    "RECLAIM_ATTEMPTS",
    "ResolvedRunDelegation",
    "RunDelegationRefused",
    "delegation_refused",
    "engine_delegation_reader",
    "engine_process_reader",
    "engine_run_delegations",
    "engine_broker_sender",
    "engine_identity_sender",
    "resolve_run_delegation",
    "run_delegation_id",
]

AGENT_RUN_KIND = "agent_run"
#: The WorkItem metadata key that names the run's delegation.
DELEGATION_KEY = "delegation_id"
#: The engine's refusal of a revoked, expired or no-longer-held delegation.
DELEGATION_INVALID = "DELEGATION_INVALID"
#: How many lease terms the delegation outlives: the item's lease horizon is the
#: run lease times the reclaims one item may take.
RECLAIM_ATTEMPTS = 3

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


@dataclass(frozen=True, slots=True)
class ResolvedRunDelegation:
    """The delegation a reclaimed run acts under, proven to belong to its owner."""

    delegation_id: str
    principal: str
    operations: tuple[str, ...]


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
        else "standing"
        if str(getattr(state.get("standing"), "value", state.get("standing")))
        != "active"
        or record.get("revoked_at") is not None
        or state.get("principal_active") is not True
        or state.get("holds_tool_scope") is not True
        else ""
    )
    if refusal:
        raise RunDelegationRefused(refusal)
    return ResolvedRunDelegation(
        delegation_id=delegation_id,
        principal=principal,
        operations=tuple(str(op) for op in record.get("operations") or ()),
    )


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
    if record.get("revoked_at") is not None or _text(state.get("standing")) != "active":
        return "DELEGATION_REVOKED"
    return None if state.get("holds_tool_scope") is True else "RIGHT_LOST"


#: The wait before a failed question about the person of a run is asked again.
_ASK_AGAIN_SECONDS = 1.0


def run_standing(
    read: DelegationStateReader | None,
    *,
    tenant: str,
    run_id: str,
    sleep: Callable[[float], None] = time.sleep,
) -> Callable[[str], str | None]:
    """Ask the engine now whether the person of a run may go on; no answer means no.

    A read that fails is repeated once after a short wait, so one lost answer does not
    end a long run. The caller runs it on a worker thread.
    """
    from arbora.epistemic import run_blocking

    def state_of(reader: DelegationStateReader) -> Mapping[str, Any] | None:
        try:
            return run_blocking(lambda: reader(run_delegation_id(run_id)))
        except Exception:
            logger.info("the person of a run is asked for once more", exc_info=True)
            sleep(_ASK_AGAIN_SECONDS)
            return run_blocking(lambda: reader(run_delegation_id(run_id)))

    def ask(principal: str) -> str | None:
        if read is None:
            return "STANDING_UNAVAILABLE"
        try:
            state = state_of(read)
        except Exception:
            logger.warning("the person of a run could not be checked", exc_info=True)
            return "STANDING_UNAVAILABLE"
        return delegation_reason(
            state, tenant=tenant, run_id=run_id, principal=principal
        )

    return ask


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
        clock: Callable[[], float],
        lease_s: float,
        read: DelegationStateReader | None = None,
    ) -> None:
        self._send = send
        self._read = read
        self._clock = clock
        self._horizon_ms = int(lease_s * RECLAIM_ATTEMPTS * 1000)

    def expires_at_ms(self) -> int:
        """The lease horizon of an item admitted now, on the injected clock."""
        return int(self._clock() * 1000) + self._horizon_ms

    async def record(
        self,
        *,
        tenant: str,
        principal: str,
        task_id: str,
        run_id: str,
        operations: Sequence[str],
        optional: Sequence[str] = (),
        within: Collection[str] = (),
        acting_as: Mapping[str, Any] | None = None,
    ) -> str:
        """Record the run's delegation and answer its id; refuse on the pinned release.

        The delegation holds every scope of ``operations`` and as many of ``optional`` as
        the user's engine roles grant. Only the engine knows those roles and it stores
        nothing it refuses, so the widest set is asked first. When the needed scopes
        alone exceed the roles, the refusal names them.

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
        token = ACTING_USER.set(acting_as)
        try:
            await self._record_or_reuse(run, operations, optional, frozenset(within))
        finally:
            ACTING_USER.reset(token)
        return delegation_id

    async def _record_or_reuse(
        self,
        run: tuple[str, ...],
        operations: Sequence[str],
        optional: Sequence[str],
        within: frozenset[str],
    ) -> None:
        """Record the run's delegation, or accept the one an earlier try recorded."""
        try:
            await self._record_widest(run, operations, optional)
        except A2ADelegationUnavailable as refusal:
            if refusal.reason != COLLISION or not await self._is_recorded(run, within):
                raise

    async def _is_recorded(self, run: tuple[str, ...], held: frozenset[str]) -> bool:
        """Whether the engine's record is this run's own and usable by this token."""
        if self._read is None:
            return False
        delegation_id, tenant, principal, run_id = run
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
        self, run: tuple[str, ...], operations: Sequence[str], optional: Sequence[str]
    ) -> None:
        """Record the widest set of scopes the engine grants, never less than ``operations``."""
        for extra in _widest_first(optional):
            code = await self._attempt(*run, (*operations, *extra))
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
        operations: Sequence[str],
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
                        "operations": sorted(set(operations)),
                        "expires_at": self.expires_at_ms(),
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


def engine_broker_sender(
    engine_provider: Callable[[], Any],
    broker: Callable[[], Awaitable[Mapping[str, Any]]],
) -> IdentitySender:
    """Send one ``Identity`` broker op under the host's identity broker.

    ``external_login`` is a broker operation: the engine accepts it only from a direct
    service identity holding exactly ``identity:authenticate``. ``broker`` resolves that
    credential's verified claims for each call (``arbora.identity.broker_credential``);
    the caller's own session never carries them.
    """

    async def send(op: Mapping[str, Any]) -> Any:
        from medulla.generated.security import decode_identity, send_identity

        client, graph = _client_and_graph(engine_provider)
        claims = await broker()
        with _client_as(client, claims) as service:
            answer = await send_identity(service, {"op": dict(op)}, graph)
        decode_identity(answer)
        payload = answer.payload
        return payload.get("value") if isinstance(payload, Mapping) else None

    return send


def engine_run_delegations(
    engine_provider: Callable[[], Any],
    *,
    clock: Callable[[], float],
    lease_s: float,
    read: DelegationStateReader | None = None,
) -> EngineRunDelegations:
    """The delegation recorder over the engine's agent-run delegation kind."""
    return EngineRunDelegations(
        engine_identity_sender(engine_provider), clock=clock, lease_s=lease_s, read=read
    )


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


def acting_session(session: Any, delegation: ResolvedRunDelegation) -> Any:
    """The session a reclaimed run acts under: the host's, carrying the run's delegation.

    The engine then runs every call of the run as the delegation's principal, the run's
    owner (``MEDULLA-IDENTITY-R744``). A host session without the service-only
    ``identity:delegate`` scope refuses: the run must not fall back to acting as the host.
    """
    if DELEGATE_SCOPE not in session.scopes:
        raise RunDelegationRefused("host_scope")
    return session.with_delegation(delegation.delegation_id)
