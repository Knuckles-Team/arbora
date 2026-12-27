"""The served process's one EG client pool and its session-routed engine view.

The ``arbora`` process reaches medulla through exactly one
:class:`~arbora.epistemic.EpistemicClientPool`, built from
``GRAPH_SERVICE_ENDPOINTS``. The operation-invoke API
(:mod:`arbora.mcp_server.served_invocation`) and the serving lifecycle's
startup composition (base graphs, catalog authorities, fleet onboarding,
co-services) share it.

Startup code addresses the engine as ``engine.graph_compute.for_graph(graph)
.async_client``. That client is a *view*: every request it sends resolves the
ambient verified :class:`~arbora.security.session.GraphSession` at call
time and binds that session's engine claims to the pooled transport for that
one request. The view never caches or widens authority, and it holds no graph
behavior of its own; EG owns every fact and every method.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from typing import Any, cast

from arbora.core.environment import read_env
from arbora.core.settings import RuntimeConfig
from arbora.epistemic import run_blocking
from arbora.security.anonymous import client_scope, session_context
from arbora.security.session import SessionRouted
from arbora.unique_records import record_body

__all__ = [
    "EngineHandles",
    "ServedEngine",
    "SessionRoutedClient",
    "engine_unbound",
    "no_process_session",
]

#: The most operations one served ``Batch`` takes.
_BATCH_OPERATIONS = 64


def no_process_session() -> None:
    """The process-session provider of a host that binds none."""
    return None


def _session_context(session: Any) -> Any:
    """The pool's :class:`ClientContext` for one verified session."""
    return _claims_context(session_context(session))


def _claims_context(claims: Mapping[str, Any]) -> Any:
    """The pool's :class:`ClientContext` for one set of verified claims."""
    from arbora.epistemic import ClientContext

    return ClientContext(
        auth_mode=str(claims.get("auth_mode", "authenticated")),
        principal=str(claims["principal"]),
        tenant=str(claims["tenant"]),
        audience=str(claims["audience"]),
        agent_id=str(claims["agent_id"]),
        roles=tuple(claims.get("roles") or ()),
        scopes=tuple(claims.get("scopes") or ()),
        policy_version=str(claims["policy_version"]),
        delegation=tuple(claims.get("delegation") or ()),
        priority=claims.get("priority"),
        delegation_id=claims.get("delegation_id"),
    )


def _door_provider(
    door: Callable[[], Any] | None, process: Callable[[], Any]
) -> Callable[[], Any]:
    """The provider of the door's own session; the process session when none."""
    return process if door is None else door


def _ambient_session(process_session: Callable[[], Any] = no_process_session) -> Any:
    """The request's verified session, else the stdio process session."""
    from arbora.security.session import SessionRequiredError, current_session

    session = current_session() or process_session()
    if session is None:
        raise SessionRequiredError("a verified GraphSession is required")
    return session


class SessionRoutedClient(SessionRouted):
    """An EG client view bound to one graph, authorized per request.

    The generated ``send_*`` functions call ``client._send``; the typed
    sub-clients (``client.control_leases.acquire(...)``) are reached by
    attribute. Both resolve the pooled transport and the ambient session's
    claims when the request is sent.
    """

    def __init__(
        self,
        pool: Any,
        graph: str,
        process_session: Callable[[], Any] = no_process_session,
    ) -> None:
        self._pool = pool
        self._graph = graph
        self._process_session = process_session
        #: The host's own session that asks which operations the engine has.
        self.operations_session = process_session

    @property
    def graph_name(self) -> str:
        return self._graph

    @property
    def writer_turns(self) -> Any:
        return getattr(self._pool, "turns", None)

    def under(self, claims: Mapping[str, Any]) -> SessionRoutedClient:
        """The same graph view, sending every request under ``claims``."""
        view = _ClaimsClient(self._pool, self._graph)
        view._context = _claims_context(claims)
        view.operations_session = self.operations_session
        return view

    async def _bound(self) -> tuple[Any, Any]:
        context = _session_context(_ambient_session(self._process_session))
        client = await self._pool.connected_client(context, self._graph)
        return client, context

    async def _send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        graph: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> Any:
        client, context = await self._bound()
        with client_scope(client, context.to_claims()):
            return await client._send(
                method,
                params,
                graph or self._graph,
                idempotency_key=idempotency_key,
            )

    async def learn_operations(self, client: Any, path: tuple[str, ...]) -> None:
        """Let ``client`` know which operations its engine has, before a call that asks.

        The client asks for them once per connection, with the engine's health read, and
        a person has no right to that read. The list belongs to the engine and not to the
        caller, so the host asks on the same connection. Only the names stay there,
        and a new connection asks again (ARBORA-OPS-R021.4.5.1.2.2).
        """
        from arbora.api.invoke.pipeline import OperationRefused

        if path not in _ASKS_FOR_OPERATIONS or not hasattr(client, "supports"):
            return
        host = self.operations_session()
        if host is None:
            return
        try:
            with client_scope(client, _session_context(host).to_claims()):
                await client.supports("SubmitWorkItem")
        except Exception as failed:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "engine_operations_unread"}
            ) from failed

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return _RoutedAttribute(self, (name,))


class _ClaimsClient(SessionRoutedClient):
    """The view under given verified claims; the ambient session is never read."""

    _context: Any

    async def _bound(self) -> tuple[Any, Any]:
        client = await self._pool.connected_client(self._context, self._graph)
        return client, self._context


class _ProcessReadClient(SessionRoutedClient):
    """A WorkItem read view under the door's process identity.

    Every request it resolves carries the process session's wire claims —
    principal, roles and scopes — with the tenant replaced by the tenant of
    the caller's verified session (ARBORA-OPS-R021.4.5.1.2.1). The tenant is
    taken from the caller's verified session and never from request input, so
    the engine's per-row tenant filter keeps every read inside the caller's
    own tenant. A host without a minted process session fails closed.
    """

    def _scoped_read_context(self) -> Any:
        """The process session's wire claims scoped to the caller's tenant."""
        from arbora.security.session import SessionRequiredError, current_session

        caller = current_session()
        if caller is None:
            raise SessionRequiredError(
                "a verified caller session is required for a WorkItem read"
            )
        process = self._process_session()
        if process is None:
            raise SessionRequiredError(
                "a minted process session is required for WorkItem reads"
            )
        return replace(_session_context(process), tenant=str(caller.tenant))

    async def _bound(self) -> tuple[Any, Any]:
        context = self._scoped_read_context()
        client = await self._pool.connected_client(context, self._graph)
        return client, context


#: The client calls that first look whether the connected engine has the operation.
_ASKS_FOR_OPERATIONS = frozenset({("work_items", "submit")})


class _RoutedAttribute:
    """A deferred attribute path on the pooled client, resolved per call."""

    def __init__(self, view: SessionRoutedClient, path: tuple[str, ...]) -> None:
        self._view = view
        self._path = path

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return _RoutedAttribute(self._view, (*self._path, name))

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        client, context = await self._view._bound()
        target: Any = client
        for part in self._path:
            target = getattr(target, part)
        await self._view.learn_operations(client, self._path)
        with client_scope(client, context.to_claims()):
            return await target(*args, **kwargs)


class _GraphView:
    def __init__(
        self, pool: Any, graph: str, process_session: Callable[[], Any]
    ) -> None:
        self.graph_name = graph
        self.async_client = SessionRoutedClient(pool, graph, process_session)


class _GraphCompute:
    """``for_graph(graph).async_client``: the shape startup composition reads."""

    def __init__(
        self, pool: Any, process_session: Callable[[], Any] = no_process_session
    ) -> None:
        self._pool = pool
        self._process_session = process_session

    def for_graph(self, graph: str) -> _GraphView:
        return _GraphView(self._pool, str(graph), self._process_session)


_PARAMETER = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def _cypher_literal(value: Any) -> str:
    """One Cypher literal for a bound parameter value (EG takes no parameters)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_cypher_literal(item) for item in value) + "]"
    raise TypeError(f"unsupported Cypher parameter type {type(value).__name__}")


def _bind_parameters(query: str, params: Mapping[str, Any] | None) -> str:
    values = dict(params or {})

    def literal(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise KeyError(f"Cypher parameter ${name} is not bound")
        return _cypher_literal(values[name])

    return _PARAMETER.sub(literal, query)


class _BlockingWorkItems:
    """EG's ``work_items`` methods, called synchronously under the ambient session.

    :mod:`arbora.work_items` (A2A tasks, browser control, messaging leases)
    calls ``engine.work_items.<verb>(...)`` from synchronous code; each verb
    runs the async EG method to completion through :func:`run_blocking`.
    """

    def __init__(self, routed: Any) -> None:
        self._routed = routed

    def get_run(self, *, tenant: str, run_id: str) -> dict[str, Any] | None:
        """Read immutable run admission through the caller-routed EG client."""
        from arbora.native_run_admission import require_lookup

        method = require_lookup(self._routed)
        return run_blocking(lambda: method(tenant=tenant, run_id=run_id))

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        method = getattr(self._routed, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            return run_blocking(lambda: method(*args, **kwargs))

        return call


#: The engine WorkItem verbs that read. On the task authority's WorkItem
#: surface they resolve the door's process identity scoped to the caller's
#: verified tenant (ARBORA-OPS-R021.4.5.1.2.1); every other verb is a write
#: and resolves the caller's own session.
_READ_VERBS = frozenset({"get", "list", "get_run", "list_transitions"})


class _ScopedTaskWorkItems:
    """The task authority's WorkItem verbs, called synchronously.

    Each read verb runs the async EG method to completion through
    :func:`run_blocking` under the door's process identity scoped to the
    caller's verified tenant; every other verb — every write — runs under the
    caller's own session (ARBORA-OPS-R021.4.5.1.2.1).

    The process sees the content of every item of the tenant, so ``get`` and ``list``
    compare the submitter that the engine recorded: a caller other than the process gets
    no item of another submitter. For an item of an older engine it names none, by leaving
    the field out; the task authority shows such a run to the owner it names, as before. ``submitters`` answers whether the engine records one.
    """

    def __init__(
        self,
        routed: Any,
        reads: Any,
        *,
        submitters: Callable[[], bool] = lambda: False,
        process: Callable[[], Any] = no_process_session,
    ) -> None:
        self._routed = routed
        self._reads = reads
        self._submitters = submitters
        self._process = process

    def get(self, **asked: Any) -> Any:
        """One item in full, or ``None`` when it is absent or somebody else's."""
        known = self._submitters()
        row = run_blocking(lambda: self._reads.get(**asked, **_told(known)))
        return row if row is None or self._visible(row, known) else None

    def list(self, **asked: Any) -> Any:
        """A page of items in full, without the items of anybody else.

        The engine leaves them out before it fills the page: otherwise somebody else's
        items could take every place in it.
        """
        known = self._submitters()
        told = {**_told(known), **self._told_who(known)}
        page = run_blocking(lambda: self._reads.list(**asked, **told))
        if not known:
            return page
        return {**page, "items": [r for r in page["items"] if self._visible(r, known)]}

    def _told_who(self, known: bool) -> dict[str, Any]:
        """Whose items to list; the process gets all, and the end of a held lease.

        The end tells the process what a restart cut off.
        """
        if not known:
            return {}
        session = _ambient_session()
        if _is_process(session, self._process()):
            return {"include_lease_expiry": True}
        return {"submitter": _principal_of(session)[0]}

    def _visible(self, row: Mapping[str, Any], known: bool) -> bool:
        session = _ambient_session()
        if not known or _is_process(session, self._process()):
            return True
        caller = dict(zip(_ACTOR, _principal_of(session), strict=True))
        return row.get("submitter", _unnamed(row, caller)) == caller

    def _source(self, name: str) -> Any:
        """The surface one verb resolves on: reads over the process-scoped
        view, every other verb under the caller."""
        return self._reads if name in _READ_VERBS else self._routed

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        method = getattr(self._source(name), name)

        def call(*args: Any, **kwargs: Any) -> Any:
            return run_blocking(lambda: method(*args, **kwargs))

        return call


#: What names the submitter of an item.
_ACTOR = ("principal", "tenant")
#: The kind of the item of an agent run.
RUN_ITEM_KIND = "orchestrator_task"


def _unnamed(row: Mapping[str, Any], caller: dict[str, str]) -> dict[str, str] | None:
    """Who may read an item whose submitter the engine does not name: a run, its owner."""
    return caller if row.get("kind") == RUN_ITEM_KIND else None


def _principal_of(session: Any) -> tuple[str, str]:
    """The principal and tenant the engine records for a request of ``session``."""
    context = _session_context(session)
    return context.principal, context.tenant


def _is_process(session: Any, process: Any) -> bool:
    """Whether the engine sees one identity in ``session`` and in arbora's process.

    Without sign-in there is one identity for both. An unknown process is nobody's own.
    """
    from arbora.security.anonymous import admitted_actor

    if admitted_actor(getattr(session, "actor", None)):
        return True
    return process is not None and _principal_of(session) == _principal_of(process)


def _told(known: bool) -> dict[str, bool]:
    """The argument of a read that only an engine with the submitter takes."""
    return {"include_submitter": True} if known else {}


class _TaskWorkItemEngine:
    """The served engine's WorkItem engine for the task authority.

    The task authority addresses its WorkItems through this surface: reads
    answer under the door's process identity scoped to the caller's verified
    tenant and every write under the caller's own session
    (ARBORA-OPS-R021.4.5.1.2.1). Its consumers are the authority and the
    reclaim and push consumers it addresses through ``work_engine()``.
    """

    def __init__(self, engine: Any) -> None:
        self._engine = engine

    @property
    def work_item_graph(self) -> str:
        """The native graph this surface's WorkItems live on."""
        return self._engine.work_item_graph

    @property
    def graph_compute(self) -> _GraphCompute:
        """The graphs under the caller's own session, for the plan that a run publishes."""
        return self._engine.graph_compute

    @property
    def process_session_client(self) -> Callable[[], SessionRoutedClient]:
        """The door's process in the caller's graph, for the records that it keeps."""
        return self._engine.process_session_client

    @property
    def work_items(self) -> _ScopedTaskWorkItems:
        """EG WorkItems: reads over the process-scoped view, writes under the caller."""
        graph = self._engine.work_item_graph
        return _ScopedTaskWorkItems(
            self._engine.caller_work_items,
            self._engine.process_read_client(graph).work_items,
            submitters=self.records_submitters,
            process=self._engine.door_session,
        )

    def records_submitters(self) -> bool:
        """Whether the connected engine records who submitted an item."""
        from arbora.a2a.run_worker import SUBMITTER_CHECK

        client = self._engine.process_read_client(self._engine.work_item_graph)
        return bool(run_blocking(lambda: client.supports(SUBMITTER_CHECK)))

    def works_for_caller(self) -> bool:
        """Whether arbora can work on a run of the current caller.

        Only the engine can say who submitted a run. No setting replaces that.
        """
        own = _is_process(_ambient_session(), self._engine.door_session())
        return own or self.records_submitters()

    def _needs_worker(self, session: Any, others: bool) -> bool:
        """``False`` for the process on its own run; refuse a caller on another's run."""
        from arbora.a2a.run_worker import CLAIM_REFUSED, RunWorkerRefused

        own = _is_process(session, self._engine.door_session())
        if own and not others:
            return False
        if (others and not own) or not self.records_submitters():
            raise RunWorkerRefused(CLAIM_REFUSED)
        return True

    def run_worker(
        self, standing: Callable[[str], str | None], *, submitter: str = ""
    ) -> Any:
        """The process as the worker of one run of the current caller, or ``None``.

        Only the process itself may name another ``submitter``, for a run that it takes
        up again after a restart. The engine compares the name in the claim.

        The submitter is the caller of the verified session. The process works on its own
        runs under its own session, so it gets ``None``. ``standing`` answers for the
        submitter it is given. The process identity reaches the
        engine's write verbs only inside the returned worker.
        """
        from arbora.a2a.run_worker import RunWorker

        session = _ambient_session()
        principal, tenant = _principal_of(session)
        submitter = submitter or principal
        if not self._needs_worker(session, submitter != principal):
            return None
        graph = self._engine.work_item_graph
        process = self._engine.process_read_client(graph)
        return RunWorker(
            _BlockingWorkItems(process.work_items),
            records=process,
            graph=graph,
            tenant=tenant,
            submitter=submitter,
            standing=lambda: standing(submitter),
        )

    def run_notes(self) -> Any:
        """Where the current caller pauses and stops the runs that they control."""
        from arbora.a2a.run_notes import RunNotes
        from arbora.a2a.run_worker import CLAIM_REFUSED, RunWorkerRefused
        from arbora.run_origin import controls_every_run

        if not self.records_submitters():
            raise RunWorkerRefused(CLAIM_REFUSED)
        session = _ambient_session()
        principal, tenant = _principal_of(session)
        reads = self._engine.process_read_client(self._engine.work_item_graph)
        door = _BlockingWorkItems(reads.work_items)
        everybody = controls_every_run(session)
        return RunNotes(door, submitter=principal, tenant=tenant, everybody=everybody)


class ServedEngine:
    """The served process's engine handle over the one EG client pool."""

    def __init__(
        self,
        pool: Any,
        process_session: Callable[[], Any] = no_process_session,
        door_session: Callable[[], Any] | None = None,
    ) -> None:
        self.pool = pool
        self.process_session = process_session
        #: The door's own session for its scoped reads; the process session when none.
        self.door_session = _door_provider(door_session, process_session)
        self.graph_compute = _GraphCompute(pool, process_session)

    @property
    def browser_control_state(self) -> Any:
        """Browser records through public EG methods under the current caller."""
        from arbora.mcp_server.browser_state import ServedBrowserState

        return ServedBrowserState(self.pool)

    def batch_typed_mutations(
        self, mutations: list[dict[str, Any]], *, session: Any
    ) -> bool:
        """Atomically persist a typed browser trace under its exact caller."""
        return self.browser_control_state.batch_typed_mutations(
            mutations, session=session
        )

    @property
    def work_item_graph(self) -> str:
        """The native graph used by this engine's WorkItem namespace."""
        from arbora.semantic_provisioning import CONTROL_GRAPH

        return CONTROL_GRAPH

    @property
    def work_items(self) -> _BlockingWorkItems:
        """EG WorkItems, held on the tenant's control graph (``__control__``)."""
        return _BlockingWorkItems(self.caller_work_items)

    @property
    def caller_work_items(self) -> Any:
        """The WorkItem methods under the caller; the door asks for the operation list."""
        client = self.graph_compute.for_graph(self.work_item_graph).async_client
        client.operations_session = self.door_session
        return client.work_items

    def process_read_client(self, graph: str) -> SessionRoutedClient:
        """The engine's read view under the door's process identity.

        Every request it resolves carries the process session's wire claims
        with the tenant of the caller's verified session
        (ARBORA-OPS-R021.4.5.1.2.1).
        """
        return _ProcessReadClient(self.pool, str(graph), self.door_session)

    def process_session_client(self) -> SessionRoutedClient:
        """The caller's session graph under the door's process identity.

        The events of a run are arbora's record (ARBORA-A2A-R001.2): the engine keeps a
        record private to the identity that wrote it, and the process writes all of them.
        """
        return self.process_read_client(
            str(_ambient_session(self.process_session).graph)
        )

    @property
    def _work_item_engine(self) -> Any:
        """The task authority's WorkItem engine (ARBORA-OPS-R021.4.5.1.2.1).

        The task authority addresses its WorkItems through this surface: its
        reads answer under the door's process identity scoped to the caller's
        verified tenant, its writes under the caller's own session. The
        engine's own ``work_items`` surface keeps the caller's session for
        every other consumer.
        """
        return _TaskWorkItemEngine(self)

    def run_notes(self) -> Any:
        """Where the current caller pauses and stops their own runs."""
        return self._work_item_engine.run_notes()

    async def health(self, graph: str) -> Mapping[str, Any]:
        """EG's own health document, read under the ambient session."""
        return await self.graph_compute.for_graph(graph).async_client.health()

    def _session_client(self) -> SessionRoutedClient:
        return self.graph_compute.for_graph(
            str(_ambient_session(self.process_session).graph)
        ).async_client

    def query_cypher(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> list[Any]:
        """Run one read-only Cypher query on the session graph through EG."""
        return self._cypher_rows(self._session_client(), query, params)

    def query_run_records(
        self,
        where: str,
        returning: str,
        params: Mapping[str, Any],
        submitter: Mapping[str, str] | None = None,
    ) -> list[Any]:
        """Read the records of one person's run as arbora's process, which wrote them.

        The process sees the rows of everybody, and the text of a work item, its run id
        included, comes from whoever submitted it. So every read names the person: the
        one of the verified session. Only the process itself reads for the ``submitter``
        that the engine recorded.
        """
        from arbora.run_records import run_record_query

        whose = {**self._person_of_run(submitter), "writer": self._record_owner()}
        query = run_record_query(where, returning, kept_by_process=True)
        return self._cypher_rows(self._run_record_client(), query, {**params, **whose})

    def _person_of_run(self, submitter: Mapping[str, str] | None) -> dict[str, str]:
        """The person whose records are read: the caller, or whom the process reads for."""
        session = _ambient_session(self.process_session)
        if submitter and _is_process(session, self.door_session()):
            return {name: submitter[name] for name in _ACTOR}
        return dict(zip(_ACTOR, _principal_of(session), strict=True))

    def _record_owner(self) -> str:
        """The owner that the engine knows arbora's process by."""
        return str(_session_context(self.door_session()).agent_id)

    def _run_record_client(self) -> SessionRoutedClient:
        """The caller's session graph as arbora's process."""
        from arbora.security.session import current_session

        if current_session() is None:
            return self._session_client()  # already the process
        return self.process_session_client()

    @staticmethod
    def _cypher_rows(
        client: SessionRoutedClient, query: str, params: Mapping[str, Any] | None
    ) -> list[Any]:
        bound = _bind_parameters(query, params)

        async def run() -> Any:
            # The public client owns decoding columns plus MessagePack row
            # blobs. Returning raw generated payload rows loses their names.
            return await client.query.cypher_read(bound)

        return list(run_blocking(run))

    def _process_view(self, caller: Any) -> SessionRoutedClient:
        """The graph of the caller's tenant, read under the process identity.

        A session can be bound to another graph for a while. The records of the process are
        in the tenant's own graph, so that one is read, whatever the session names.

        The engine shows a record of the process to nobody else, and a reader who may not
        see it gets an empty answer. So whoever needs such a record reads it here.
        """
        process = self.door_session()
        if process is None:
            raise RuntimeError("a process session is required for a process read")
        from arbora.security.request_identity import home_graph

        tenant = str(caller.tenant)
        view = _ClaimsClient(self.pool, home_graph(tenant))
        view._context = replace(_session_context(process), tenant=tenant)
        return view

    def process_cypher(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> list[Any]:
        """Read records of the process for the ambient caller's tenant."""
        view = self._process_view(_ambient_session(self.process_session))
        bound = _bind_parameters(query, params)
        return list(run_blocking(lambda: view.query.cypher_read(bound)))

    async def process_cypher_async(
        self, query: str, params: Mapping[str, Any] | None = None, *, session: Any
    ) -> list[Any]:
        """:meth:`process_cypher` on this loop for exactly ``session``."""
        from arbora.security.session import resolve_session

        caller = resolve_session(session, required_scope="kg:read")
        view = self._process_view(caller)
        rows = await view.query.cypher_read(_bind_parameters(query, params))
        resolve_session(caller, required_scope="kg:read")
        return list(rows)

    async def query_cypher_async(
        self,
        query: str,
        params: Mapping[str, Any] | None = None,
        *,
        session: Any = None,
    ) -> list[Any]:
        """Read through the public client on this loop under one exact caller."""
        from arbora.security.session import resolve_session

        caller = resolve_session(session, required_scope="kg:read")
        bound = _bind_parameters(query, params)
        async with self.pool.bind(
            _session_context(caller), caller.graph, required_scope="kg:read"
        ) as client:
            resolve_session(caller, required_scope="kg:read")
            result = await client.query.cypher_read(bound)
            resolve_session(caller, required_scope="kg:read")
            return list(result)

    def add_node(
        self,
        node_id: str,
        label: str,
        properties: Mapping[str, Any] | None = None,
    ) -> str:
        """Create one labelled node, or set these fields of it and keep the others.

        EG ``AddNode`` would replace every field of a node that is there already.
        """
        self._create_or_set(node_id, label, properties)
        return node_id

    def _create_or_set(
        self, node_id: str, label: str, properties: Mapping[str, Any] | None
    ) -> None:
        key = f"arbora:add-node:{node_id}:{uuid.uuid4().hex}"
        client = self._session_client()
        if self._create(client, node_id, label, properties, key=key):
            return
        body = record_body(label, properties)
        self.compare_and_set_node(node_id, {}, body, idempotency_key=f"{key}:set")

    def create_node(
        self,
        node_id: str,
        label: str,
        properties: Mapping[str, Any] | None = None,
    ) -> bool:
        """Create one labelled node through EG ``CreateNodeIfAbsent``.

        An append-only record with a unique id (a ``RunEvent``) is a create,
        not an upsert. EG 2.27.2 refuses ``AddNode`` on a graph whose write
        path is cold (``INTERNAL: unclassified engine refusal``) while
        ``CreateNodeIfAbsent`` on the same graph is admitted. Returns whether
        this call created the node.
        """
        return self._create(
            self._session_client(),
            node_id,
            label,
            properties,
            key=_key_of_create(node_id),
        )

    def create_run_record(
        self, node_id: str, label: str, properties: Mapping[str, Any]
    ) -> bool:
        """Create one record of a run as arbora's process, naming the run's person.

        The person is the one of the verified session, never one that the record brings.
        Any other label or kind of event is refused, so this writes nothing else.
        """
        from arbora.run_records import RUN_RECORD_KINDS

        if label != "RunEvent" or properties.get("event_type") not in RUN_RECORD_KINDS:
            raise ValueError("not a record of a run")
        return self._keep_record(
            node_id, label, {**properties, **self._person_of_run(None)}
        )

    def _keep_record(self, node_id: str, label: str, body: dict[str, Any]) -> bool:
        """Create the record as a private row of the process."""
        # The engine lets nobody else name this owner or change a row of it.
        owned = {"_owner_id": self._record_owner(), "_shared_scope": "private"}
        return self._create(
            self._run_record_client(),
            node_id,
            label,
            {**body, **owned},
            key=_key_of_create(node_id),
        ) or self._require_kept(body)

    def _require_kept(self, properties: Mapping[str, Any]) -> bool:
        """``False`` for a repeat of a kept record; a row of somebody else is an error."""
        names = {name: properties.get(name) for name in ("run_id", "event_id")}
        if self.query_run_records(
            "e.event_id = $event_id", "e.event_id AS event_id LIMIT 1", names
        ):
            return False
        raise RuntimeError("the id of this record is taken by another row")

    def create_client_session(
        self, node_id: str, label: str, properties: Mapping[str, Any]
    ) -> bool:
        """Record a client's session as arbora's process (ARBORA-IDENTITY-R026.2).

        A person without the general right to write can connect too. Any other label is
        refused, and so is a record that names somebody else than the verified session.
        """
        session = _ambient_session(self.process_session)
        named = (properties.get("principal"), properties.get("tenant"))
        if label != "ClientSession" or named != (
            session.actor.actor_id,
            session.tenant,
        ):
            raise ValueError("not the session record of the caller")
        return self._create(
            self.process_read_client(str(session.graph)),
            node_id,
            label,
            properties,
            key=_key_of_create(node_id),
        )

    def protects_records(self, kind: str) -> bool:
        """Whether the engine takes records of ``kind`` from its System identity only."""
        from medulla.generated import send_by_id

        client = self.process_read_client(self._session_client().graph_name)

        async def run() -> Any:
            return await send_by_id(
                client, "Introspect", {"section": "build"}, client.graph_name
            )

        page = run_blocking(run)
        rows = page.get("rows") if isinstance(page, Mapping) else None
        return kind in ((rows[0].get("protected_kinds") if rows else None) or ())

    @staticmethod
    def _create(
        client: SessionRoutedClient,
        node_id: str,
        label: str,
        properties: Mapping[str, Any] | None,
        *,
        key: str,
    ) -> bool:
        import msgpack
        from medulla.generated.graph import send_create_node_if_absent

        body = record_body(label, properties)
        params = {
            "node_id": node_id,
            "properties_msgpack": msgpack.packb(body, use_bin_type=True),
        }

        async def run() -> Any:
            return await send_create_node_if_absent(
                client,
                params,
                client.graph_name,
                idempotency_key=key,
            )

        return bool(run_blocking(run))

    def create_nodes(
        self, label: str, rows: Sequence[tuple[str, Mapping[str, Any]]]
    ) -> list[bool]:
        """:meth:`create_node` for several nodes, up to the engine's batch bound at once."""
        client = self._session_client()
        operations = [
            {
                "op": "CreateNodeIfAbsent",
                "node_id": node_id,
                "properties": record_body(label, properties),
            }
            for node_id, properties in rows
        ]

        async def run() -> list[Any]:
            answers: list[Any] = []
            for start in range(0, len(operations), _BATCH_OPERATIONS):
                some = operations[start : start + _BATCH_OPERATIONS]
                answers += await client.nodes.batch(some)
            return answers

        return [bool(answer.get("created")) for answer in run_blocking(run)]

    def compare_and_set_node(
        self,
        node_id: str,
        conditions: Mapping[str, Any],
        updates: Mapping[str, Any],
        *,
        idempotency_key: str,
    ) -> bool:
        """Merge ``updates`` into one node iff every condition holds (EG CAS).

        EG ``CompareAndSetNodeFields`` reads a missing field as ``None``, keeps
        every untouched property and re-files the node's labels when a label
        field changes. Returns whether the merge applied.
        """
        import msgpack
        from medulla.generated.graph import send_compare_and_set_node_fields

        client = self._session_client()
        params = {
            "node_id": node_id,
            "conditions_msgpack": msgpack.packb(dict(conditions), use_bin_type=True),
            "updates_msgpack": msgpack.packb(dict(updates), use_bin_type=True),
        }

        async def run() -> Any:
            return await send_compare_and_set_node_fields(
                client,
                params,
                client.graph_name,
                idempotency_key=idempotency_key,
            )

        return bool(run_blocking(run))


class EngineAttachments:
    """The local engines one host is attached to, by endpoint address, and its spawn count.

    The ``attachments`` of the host's engine handles; the lock guards both.
    """

    def __init__(self) -> None:
        self.attached: dict[str, Any] = {}
        self.lock = threading.Lock()
        self.spawned = 0


def _key_of_create(node_id: str) -> str:
    """A key for one create; the engine would repeat its yes to a second one."""
    return f"arbora:create-node:{node_id}:{uuid.uuid4().hex}"


def _build_process_pool(settings: RuntimeConfig, attachments: EngineAttachments) -> Any:
    """Build the one EG client pool of a host from its configured endpoint.

    With ``GRAPH_SERVICE_ENDPOINTS`` unset, the host attaches to the local
    loopback engine and starts one only when none answers
    (``ARBORA-DEPLOY-R018.9``). A configured endpoint never starts an engine.
    """
    from medulla import MedullaClient

    from arbora.epistemic import ConnectClient, EpistemicClientPool
    from arbora.mcp_server.composition import (
        attach_reused_engine,
        configured_engine_address,
        parse_engine_endpoint,
        require_remote_engine_credential,
        start_local_engine,
    )

    if configured := configured_engine_address(settings):
        # A configured endpoint is connect-only: nothing starts locally.
        endpoint = parse_engine_endpoint(configured)
        require_remote_engine_credential(endpoint)
        if str(read_env("ENGINE_REUSE")).strip().lower() in {"1", "true"}:
            attach_reused_engine(endpoint)
    else:
        endpoint = start_local_engine(settings, attachments)
    return EpistemicClientPool(
        cast(ConnectClient, MedullaClient.connect),
        **endpoint.client_kwargs(),
    )


def engine_unbound() -> Any:
    """The engine provider of a server composed without an engine."""
    raise RuntimeError("this server was composed without an engine")


def _pool_factory_over(
    pool_factory: Callable[[], Any] | None,
    config: RuntimeConfig,
    attachments: EngineAttachments,
) -> Callable[[], Any]:
    """The given pool factory, or the process pool over the host's config."""
    if pool_factory is not None:
        return pool_factory
    return partial(_build_process_pool, config, attachments)


class EngineHandles:
    """One host's EG client pool and its engine handle (ARBORA-HOST-R039.8).

    The ``engine`` field of the host context. The pool is built on first use and
    the handle is rebuilt only when the pool changes; both live under this
    object's own lock, so two hosts hold two separate pools.
    """

    __slots__ = (
        "_engine",
        "_lock",
        "_pool",
        "_pool_factory",
        "_process_session",
        "_door_session",
        "attachments",
    )

    def __init__(
        self,
        pool_factory: Callable[[], Any] | None = None,
        process_session: Callable[[], Any] = no_process_session,
        *,
        config: RuntimeConfig,
        door_session: Callable[[], Any] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._process_session = process_session
        self._door_session = door_session
        self._pool: Any = None
        self._engine: ServedEngine | None = None
        #: The local engines this host started or attached to.
        self.attachments = EngineAttachments()
        self._pool_factory = _pool_factory_over(pool_factory, config, self.attachments)

    def pool(self) -> Any:
        """This host's one EG client pool, built on first use."""
        with self._lock:
            if self._pool is None:
                self._pool = self._pool_factory()
            return self._pool

    def served(self) -> ServedEngine:
        """This host's engine handle over :meth:`pool`."""
        pool = self.pool()
        with self._lock:
            if self._engine is None or self._engine.pool is not pool:
                self._engine = ServedEngine(
                    pool, self._process_session, self._door_session
                )
            return self._engine

    async def connected(self, session: Any) -> Any:
        """The pool's own client for one verified ``session``, on the running loop."""
        return await self.pool().connected_client(
            _session_context(session), str(session.graph)
        )

    def reset(self) -> None:
        """Forget the pool and the handle (process teardown only)."""
        with self._lock:
            self._pool = None
            self._engine = None
