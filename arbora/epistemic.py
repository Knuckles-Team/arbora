"""Medulla client context, pooling, and topology composition.

RF-ADR-009 keeps graph behavior in :mod:`medulla`.  This module owns
only arbora process concerns: translating verified actor authority into the
client's request-context shape, keeping one transport client per named graph,
and translating the engine-authored placement/topology responses used for
routing.  It deliberately contains no graph query, mutation, or fleet-catalog
logic.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import contextvars
import inspect
import logging
import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Protocol, Self

from arbora.bound_client import requiring_claims
from arbora.core.engine_loop import ENGINE_LOOP, EngineLoop
from arbora.core.turns import WriterTurns
from arbora.security.anonymous import client_scope

logger = logging.getLogger(__name__)

PLACEMENT_READ_SCOPE = "cluster:placement-read"
TOPOLOGY_READ_SCOPE = "cluster:topology-read"
SERVICE_READ_SCOPE = "service:read"


class AuthorityError(PermissionError):
    """Verified actor authority is absent, inconsistent, or insufficient."""


class AnonymousClientUnavailableError(RuntimeError):
    """The selected provider cannot represent explicit anonymous transport."""

    code = "anonymous_client_upgrade_required"


class TenantGraphBindingError(AuthorityError):
    """A named graph was requested under a tenant other than its bound tenant."""


class VerifiedActor(Protocol):
    """The generic subset of an authenticated actor needed by arbora."""

    actor_id: str
    tenant_id: str
    roles: Iterable[str]
    authenticated: bool

    def ensure_credential_current(self) -> None:
        """Raise when the already-verified credential is no longer current."""


class EpistemicClient(Protocol):
    """The existing EG client operations composed by this adapter."""

    placement: Any
    cluster_topology: Any

    def use_verified_context(self, context: Mapping[str, Any]) -> Any:
        """Bind request-local verified claims and restore the prior binding."""

    async def health(self) -> dict[str, Any]:
        """Return the engine-authored health document."""

    async def close(self) -> None:
        """Close the transport."""


ConnectClient = Callable[..., Awaitable[EpistemicClient]]


def _non_empty(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AuthorityError(f"{name} must be a non-empty string")
    return value


def _string_tuple(name: str, values: Iterable[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{name} must be an iterable of strings")
    rendered = tuple(values)
    seen: set[str] = set()
    for value in rendered:
        _non_empty(f"{name} entry", value)
        if value in seen:
            raise AuthorityError(f"{name} contains duplicate entry {value!r}")
        seen.add(value)
    return rendered


@dataclass(frozen=True, slots=True)
class ClientContext:
    """Immutable authority in the exact base shape accepted by the EG client."""

    principal: str
    tenant: str
    audience: str
    agent_id: str
    roles: tuple[str, ...]
    scopes: tuple[str, ...]
    policy_version: str
    delegation: tuple[str, ...] = ()
    priority: str | None = None
    oidc_token: str | None = None
    auth_mode: str = "authenticated"
    #: The agent run that asks; the engine then narrows the rights to its delegation.
    delegation_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("principal", "tenant", "audience", "agent_id", "policy_version"):
            _non_empty(name, getattr(self, name))
        object.__setattr__(self, "roles", _string_tuple("roles", self.roles))
        object.__setattr__(self, "scopes", _string_tuple("scopes", self.scopes))
        object.__setattr__(
            self, "delegation", _string_tuple("delegation", self.delegation)
        )
        for name in ("priority", "oidc_token", "delegation_id"):
            value = getattr(self, name)
            if value is not None:
                _non_empty(name, value)
        if self.principal == self.agent_id:
            if self.delegation:
                raise AuthorityError(
                    "delegation must be empty when principal is the effective agent"
                )
        elif (
            len(self.delegation) < 2
            or self.delegation[0] != self.principal
            or self.delegation[-1] != self.agent_id
        ):
            raise AuthorityError(
                "delegation must run from principal to the effective agent"
            )

    @classmethod
    def from_actor(
        cls,
        actor: VerifiedActor,
        *,
        tenant: str,
        audience: str,
        scopes: Iterable[str],
        policy_version: str,
        agent_id: str | None = None,
        delegation: Iterable[str] = (),
        priority: str | None = None,
        oidc_token: str | None = None,
    ) -> Self:
        """Translate one already-verified actor without minting authority.

        The explicit tenant must match the actor's verified tenant.  Credential
        freshness is checked before any claims are detached from the actor.
        """

        from arbora.security.anonymous import admitted_actor

        anonymous = admitted_actor(actor)
        if not getattr(actor, "authenticated", False) and not anonymous:
            raise AuthorityError(
                "actor authority was not minted from verified identity"
            )
        ensure_current = getattr(actor, "ensure_credential_current", None)
        if not callable(ensure_current):
            raise AuthorityError("verified actor has no credential freshness check")
        ensure_current()
        principal = _non_empty("actor.actor_id", getattr(actor, "actor_id", None))
        actor_tenant = _non_empty("actor.tenant_id", getattr(actor, "tenant_id", None))
        requested_tenant = _non_empty("tenant", tenant)
        if actor_tenant != requested_tenant:
            raise AuthorityError(
                "requested tenant does not match verified actor tenant"
            )
        effective_agent = agent_id or principal
        return cls(
            auth_mode="none" if anonymous else "authenticated",
            principal=principal,
            tenant=requested_tenant,
            audience=audience,
            agent_id=effective_agent,
            roles=tuple(getattr(actor, "roles", ())),
            scopes=tuple(scopes),
            policy_version=policy_version,
            delegation=tuple(delegation),
            priority=priority,
            oidc_token=oidc_token,
        )

    def require_scope(self, scope: str) -> None:
        """Fail closed unless this context carries the exact EG policy action."""

        required = _non_empty("scope", scope)
        if required not in self.scopes:
            raise AuthorityError(
                f"verified context is missing required scope {required!r}"
            )

    def with_scopes(self, scopes: Iterable[str]) -> Self:
        """Return a context with an explicitly replaced scope set."""

        return replace(self, scopes=tuple(scopes))

    def to_claims(self) -> dict[str, Any]:
        """Return a detached mapping accepted by ``validate_request_context``."""

        claims: dict[str, Any] = {
            "principal": self.principal,
            "tenant": self.tenant,
            "audience": self.audience,
            "agent_id": self.agent_id,
            "roles": list(self.roles),
            "scopes": list(self.scopes),
            "policy_version": self.policy_version,
            "delegation": list(self.delegation),
        }
        if self.auth_mode == "none":
            claims["auth_mode"] = "none"
        return claims | self._optional_claims()

    def _optional_claims(self) -> dict[str, Any]:
        """The claims that a request holds only when they apply."""
        named = ("priority", "oidc_token", "delegation_id")
        found = {name: getattr(self, name) for name in named}
        return {name: value for name, value in found.items() if value is not None}


@dataclass(frozen=True, slots=True)
class GraphPlacement:
    """The engine-authored placement fields arbora uses for one graph."""

    tenant: str
    graph: str
    route_id: str
    placed: bool
    stale: bool
    group: int
    epoch: int
    fencing_token: int
    endpoints: tuple[str, ...]

    @classmethod
    def from_engine(
        cls, payload: Mapping[str, Any], *, tenant: str, graph: str
    ) -> Self:
        """Translate a client-validated placement response and recheck its target."""

        if payload.get("authoritative") is not True:
            raise RuntimeError("engine returned a non-authoritative placement route")
        if payload.get("tenant_ref") != tenant or payload.get("partition_ref") != graph:
            raise TenantGraphBindingError(
                "engine returned placement for a different tenant or graph"
            )
        endpoints = payload.get("endpoints")
        if not isinstance(endpoints, list) or not all(
            isinstance(endpoint, str) and endpoint for endpoint in endpoints
        ):
            raise RuntimeError("engine returned malformed placement endpoints")
        try:
            return cls(
                tenant=tenant,
                graph=graph,
                route_id=_non_empty("route_id", payload["route_id"]),
                placed=payload["placed"],
                stale=payload["stale"],
                group=payload["group"],
                epoch=payload["epoch"],
                fencing_token=payload["fencing_token"],
                endpoints=tuple(endpoints),
            )
        except KeyError as exc:
            raise RuntimeError("engine returned an incomplete placement route") from exc


@dataclass(frozen=True, slots=True)
class ClusterTopology:
    """The identity and monotonic fences from a verified topology snapshot."""

    cluster_id: str
    membership_epoch: int
    placement_epoch: int
    groups: tuple[Mapping[str, Any], ...]

    @classmethod
    def from_engine(cls, payload: Mapping[str, Any]) -> Self:
        try:
            groups = payload["groups"]
            if not isinstance(groups, list):
                raise TypeError
            return cls(
                cluster_id=_non_empty("cluster_id", payload["cluster_id"]),
                membership_epoch=payload["membership_epoch"],
                placement_epoch=payload["placement_epoch"],
                groups=tuple(groups),
            )
        except (KeyError, TypeError) as exc:
            raise RuntimeError(
                "engine returned an incomplete topology snapshot"
            ) from exc


class KeptClients:
    """The open engine clients of the lasting loop, between two requests of it.

    A request takes a client for itself and gives it back, so one that hangs or fails
    can break no other. A client heals itself: it connects again after its engine went
    away. It holds no rights; each request brings those of its caller.
    """

    def __init__(self, most: int) -> None:
        self._most = most
        #: The one that was used last stands at the end.
        self._idle: list[tuple[object, str, EpistemicClient]] = []

    def take(self, pool: object, graph: str) -> EpistemicClient | None:
        for at in reversed(range(len(self._idle))):
            owner, bound, client = self._idle[at]
            if owner is pool and bound == graph:
                del self._idle[at]
                return client
        return None

    async def give_back(self, clients: _CallClients) -> None:
        self._idle += [
            (pool, graph, client)
            for pool, by_graph in clients.of.items()
            for graph, client in by_graph.items()
        ]
        while len(self._idle) > self._most:
            await self._idle.pop(0)[2].close()

    @contextlib.asynccontextmanager
    async def lent(self) -> AsyncIterator[None]:
        """What the block connects or takes from here is its own until it ends."""
        owned = _CallClients(self)
        token = _call_clients.set(owned)
        try:
            yield
        finally:
            _call_clients.reset(token)
            await self.give_back(owned)

    async def close(self) -> None:
        idle, self._idle = self._idle, []
        await _close_clients(client for _pool, _graph, client in idle)


class _CallClients:
    """The clients of one blocking request, by pool and graph.

    They must not replace the clients that the pool keeps for the loop of the host.
    """

    def __init__(self, kept: KeptClients | None = None) -> None:
        self.of: dict[object, dict[str, EpistemicClient]] = {}
        self._kept = kept

    def by_graph(self, pool: object) -> dict[str, EpistemicClient]:
        return self.of.setdefault(pool, {})

    def every(self) -> list[EpistemicClient]:
        return [client for by_graph in self.of.values() for client in by_graph.values()]

    def idle(self, pool: object, graph: str) -> EpistemicClient | None:
        return None if self._kept is None else self._kept.take(pool, graph)


_call_clients: contextvars.ContextVar[_CallClients | None] = contextvars.ContextVar(
    "arbora_call_clients", default=None
)


async def _close_clients(clients: Iterable[EpistemicClient]) -> None:
    failures: list[Exception] = []
    for client in clients:
        try:
            await client.close()
        except Exception as exc:  # Close all owned transports before reporting.
            logger.debug("temporary client close failed", exc_info=True)
            failures.append(exc)
    if failures:
        raise ExceptionGroup("temporary client cleanup failed", failures)


@contextlib.asynccontextmanager
async def temporary_client_scope() -> AsyncIterator[None]:
    """Own request-loop transports until their readers have been joined."""
    owned = _CallClients()
    token = _call_clients.set(owned)
    try:
        yield
    finally:
        _call_clients.reset(token)
        cleanup = asyncio.create_task(_close_clients(owned.every()))
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
        cleanup.result()  # A close failure must remain visible.
        if cancelled:
            raise asyncio.CancelledError


class EpistemicClientPool:
    """Own exactly one long-lived EG transport client per named graph.

    A graph becomes tenant-bound on first use.  Reusing the graph name under a
    different tenant is rejected before a client or request context is exposed.
    Every usable client is yielded only inside ``use_verified_context`` so the
    first connection's claims can never become ambient authority for a later
    operation.
    """

    def __init__(self, connect: ConnectClient, /, **connect_kwargs: Any) -> None:
        if "graph_name" in connect_kwargs or "verified_context" in connect_kwargs:
            raise ValueError(
                "graph_name and verified_context are owned by EpistemicClientPool"
            )
        from arbora.security.anonymous import enabled

        self._auth_mode = "none" if enabled() else "authenticated"
        if self._auth_mode == "none":
            parameters = inspect.signature(connect).parameters.values()
            if not any(
                parameter.name == "auth_mode"
                or parameter.kind == inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            ):
                raise AnonymousClientUnavailableError(
                    "Explicit anonymous serving requires an medulla client "
                    "with connect(auth_mode='none') support; upgrade the matching "
                    "client and server before selecting ARBORA_AUTH_MODE=none"
                )
        self._connect = requiring_claims(connect)
        self._connect_kwargs = dict(connect_kwargs)
        # A transport client is bound to the event loop that connected it and
        # is never driven from another loop. Each loop that uses a graph owns
        # its own client for it: startup composition, the serving loop and a
        # worker loop each connect their own, and none is handed to another.
        self._clients: dict[asyncio.AbstractEventLoop, dict[str, EpistemicClient]] = {}
        self._graph_tenants: dict[str, str] = {}
        self._lock = threading.Lock()
        self._closed = False
        self.turns = WriterTurns()

    @property
    def graph_count(self) -> int:
        """The number of graphs with a long-lived client on any loop."""
        return len(set().union(*self._clients.values()))

    def _loop_clients(
        self, loop: asyncio.AbstractEventLoop
    ) -> dict[str, EpistemicClient]:
        """The clients ``loop`` owns; a closed loop's clients are dropped.

        Called under the pool lock. A closed loop can never drive its
        transports again, so its entries are released rather than reused.
        """
        for closed in [owner for owner in self._clients if owner.is_closed()]:
            del self._clients[closed]
        return self._clients.setdefault(loop, {})

    async def _client_for(self, context: ClientContext, graph: str) -> EpistemicClient:
        if context.auth_mode != self._auth_mode:
            raise AuthorityError("Client pool authentication mode mismatch")
        target = _non_empty("graph", graph)
        loop = asyncio.get_running_loop()
        of_the_call = _call_clients.get()
        with self._lock:
            clients = (
                self._loop_clients(loop)
                if of_the_call is None
                else of_the_call.by_graph(self)
            )
            existing = self._cached_client(context, target, clients)
            if existing is not None:
                return existing
        authority = (
            {"auth_mode": "none"}
            if self._auth_mode == "none"
            else {"verified_context": context.to_claims()}
        )
        client = await self._open(target, authority)
        surplus: EpistemicClient | None = None
        refusal: Exception | None = None
        with self._lock:
            try:
                current = self._cached_client(context, target, clients)
            except Exception as exc:
                logging.getLogger(__name__).debug(
                    "re-raised after closing the transport", exc_info=True
                )
                refusal, surplus = exc, client
            else:
                if current is not None:
                    surplus, client = client, current
                else:
                    self._graph_tenants[target] = context.tenant
                    clients[target] = client
        if surplus is not None:
            await surplus.close()
        if refusal is not None:
            raise refusal
        return client

    async def _open(self, target: str, authority: dict[str, Any]) -> EpistemicClient:
        """A new client, or an open one that the lasting loop kept."""
        of_the_call = _call_clients.get()
        kept = None if of_the_call is None else of_the_call.idle(self, target)
        return kept or await self._connect(
            graph_name=target, **authority, **self._connect_kwargs
        )

    def _cached_client(
        self,
        context: ClientContext,
        target: str,
        clients: dict[str, EpistemicClient],
    ) -> EpistemicClient | None:
        """Resolve the running loop's own client while the pool lock protects admission."""
        self._check_binding(target, context)
        return clients.get(target)

    def _check_binding(self, target: str, context: ClientContext) -> None:
        if self._closed:
            raise RuntimeError("epistemic client pool is closed")
        bound_tenant = self._graph_tenants.get(target)
        if bound_tenant is not None and bound_tenant != context.tenant:
            raise TenantGraphBindingError(
                f"graph {target!r} is already bound to another tenant"
            )

    async def connected_client(
        self, context: ClientContext, graph: str
    ) -> EpistemicClient:
        """Return the graph-bound transport client, connecting on first use.

        ``context`` names the tenant of the connection and gives no authority: the
        client refuses every request until its user binds the claims of a caller with
        ``client_scope``. Use :meth:`bind` wherever the caller is known here.
        """

        return await self._client_for(context, graph)

    @contextlib.asynccontextmanager
    async def stated_run(
        self, graph: str, run: Mapping[str, str]
    ) -> AsyncIterator[EpistemicClient]:
        """A client of its own that states ``run``, for an engine without sign-in.

        No delegation names the author there, so the engine stores the statement and
        marks it as not verified (ARBORA-FLEET-R170.15).
        """
        if self._auth_mode != "none":
            raise AuthorityError("a run is stated only where nobody signs in")
        client = await self._connect(
            graph_name=_non_empty("graph", graph),
            auth_mode="none",
            agent_run=dict(run),
            **self._connect_kwargs,
        )
        try:
            yield client
        finally:
            await client.close()

    @contextlib.asynccontextmanager
    async def bind(
        self,
        context: ClientContext,
        graph: str,
        *,
        required_scope: str | None = None,
    ) -> AsyncIterator[EpistemicClient]:
        """Yield a graph-bound client under task-local verified authority."""

        if required_scope is not None:
            context.require_scope(required_scope)
        client = await self._client_for(context, graph)
        manager = client_scope(client, context.to_claims())
        with manager:
            yield client

    async def close(self) -> None:
        """Close every owned transport once and permanently close the pool."""

        loop = asyncio.get_running_loop()
        with self._lock:
            if self._closed:
                return
            self._closed = True
            clients = tuple(self._clients.get(loop, {}).values())
            self._clients.clear()
            self._graph_tenants.clear()
        for client in clients:
            await client.close()


class TopologyAdapter:
    """Translate EG placement, topology, and health APIs for arbora callers."""

    def __init__(self, pool: EpistemicClientPool) -> None:
        self._pool = pool

    async def placement(
        self, context: ClientContext, graph: str, *, client_epoch: int = 0
    ) -> GraphPlacement:
        async with self._pool.bind(
            context, graph, required_scope=PLACEMENT_READ_SCOPE
        ) as client:
            payload = await client.placement.route(
                context.tenant, graph, client_epoch=client_epoch
            )
        return GraphPlacement.from_engine(payload, tenant=context.tenant, graph=graph)

    async def topology(
        self,
        context: ClientContext,
        graph: str,
        *,
        expected_cluster_id: str | None = None,
        min_membership_epoch: int | None = None,
        min_placement_epoch: int | None = None,
    ) -> ClusterTopology:
        async with self._pool.bind(
            context, graph, required_scope=TOPOLOGY_READ_SCOPE
        ) as client:
            payload = await client.cluster_topology.members(
                expected_cluster_id=expected_cluster_id,
                min_membership_epoch=min_membership_epoch,
                min_placement_epoch=min_placement_epoch,
            )
        return ClusterTopology.from_engine(payload)

    async def health(self, context: ClientContext, graph: str) -> Mapping[str, Any]:
        async with self._pool.bind(
            context, graph, required_scope=SERVICE_READ_SCOPE
        ) as client:
            return await client.health()


def _loop_is_running() -> bool:
    """Whether this thread is inside a running event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def run_blocking(coroutine_factory: Any) -> Any:
    """Run one EG request to completion from synchronous code.

    In a host it runs on the one lasting engine loop (ARBORA-HOST-R053.6), under a copy of
    the caller's context, so the ambient session still authorizes it. A process without a
    host, such as a command, asks through a loop of its own for this request.
    """
    engine_loop = ENGINE_LOOP.loop
    if engine_loop is not None:
        return engine_loop.run(coroutine_factory)
    return _run_alone(coroutine_factory)


def _run_alone(coroutine_factory: Any) -> Any:
    """One request on a loop that begins and ends with it."""

    async def request() -> Any:
        async with temporary_client_scope():
            return await coroutine_factory()

    if not _loop_is_running():
        # Outside the probe's except block, so an engine refusal is not chained
        # onto "no running event loop" (ARBORA-HOST-R001.2.7).
        return asyncio.run(request())
    context = contextvars.copy_context()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(context.run, asyncio.run, request()).result()


def lasting_engine_loop(at_once: int) -> EngineLoop:
    """The engine loop of a host, with at most ``at_once`` connections at work."""
    return EngineLoop(KeptClients(at_once), at_once)
