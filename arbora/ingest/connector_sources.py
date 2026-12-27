"""Connector sources served through the composed SDK sync runner (ARBORA-OPS-R020.6).

:class:`ConnectorIngestRunner` is the ``ingest_runner`` service for connector
sources. It lists each fleet server's declared sources out of the pack that the
engine admitted (``connector://resources`` in the fleet catalog; only a server
without such a pack is asked itself), and syncs one source as one engine WorkItem: submit, claim, run
:class:`~scion_sdk.ingest.source_sync.SourceSyncRunner` with every
tool call admitted through the governed fleet gateway, then commit the outcome.
Status comes from the shared engine KV checkpoint the SDK runner writes.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from functools import lru_cache
from itertools import chain
from types import MappingProxyType
from typing import Any, NamedTuple, cast

from pydantic import ValidationError
from scion_sdk.ingest.service import KnowledgeIngest
from scion_sdk.ingest.source_sync import (
    CHECKPOINT_NAMESPACE,
    ContractSource,
    KvSourceCheckpoints,
    SourceCheckpointState,
    SourceSyncError,
    SourceSyncReport,
    SourceSyncRunner,
    checkpoint_key,
)
from scion_sdk.ingest.transport import MedullaIngestTransport
from scion_sdk.manifest.sources import IngestSourceDeclaration

from arbora.api.domain.ingest.service import (
    IngestJobControlReceipt,
    IngestJobInventory,
    IngestJobKind,
    IngestJobRecord,
    IngestJobStatus,
    IngestPackInventory,
    IngestPackRecord,
    IngestSourceInventory,
    IngestSourceRecord,
    IngestSourceState,
    IngestSubmissionKind,
    IngestSubmissionReceipt,
    IngestSyncReceipt,
)
from arbora.api.domain.ingest.source_readers import (
    ReadersOf,
    administrators_only,
    for_each_person,
    with_readers,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.work_item_errors import WorkItemBackendUnavailable
from arbora.fleet.connector_read import read_connector
from arbora.fleet.declarations import RESOURCES_URI, parse_declaration
from arbora.ingest.accepted_contract import (
    ContractWatch,
    accepted_contract_source,
    refusal_detail,
    show_refused_sync,
)
from arbora.observer.ci_gate import changed_runs, emit_changes
from arbora.security.person_reading import require_present_rights

__all__ = [
    "SOURCE_SYNC_KIND",
    "SUBMISSION_KIND",
    "ConnectorIngestRunner",
    "FleetSourceSession",
]

#: The prefix of a failed sync's WorkItem ``error_ref``.
_ERROR_REF = "ingest-source-error"


def _error_ref(reason: str | None, engine_code: str | None) -> str | None:
    """The WorkItem ``error_ref`` of a failed sync: its reason and engine code."""
    if not reason:
        return None
    return f"{_ERROR_REF}:{reason}" + (f":{engine_code}" if engine_code else "")


def _parse_error_ref(value: Any) -> tuple[str | None, str | None]:
    """The reason and engine code a job's ``error_ref`` carries."""
    if not isinstance(value, str) or not value.startswith(_ERROR_REF + ":"):
        return None, None
    _, _, rest = value.partition(":")
    reason, _, engine_code = rest.partition(":")
    return reason or None, engine_code or None


#: The engine WorkItem kind of one connector source sync.
SOURCE_SYNC_KIND = "arbora.ingest.source_sync"
#: The engine WorkItem kind of one queued ingest submission; a worker leases it.
SUBMISSION_KIND = "arbora.ingest.submission"
#: The work items that the ``ingest.jobs`` operations know; any other is not found.
_JOB_KINDS = frozenset({SOURCE_SYNC_KIND, SUBMISSION_KIND})
#: The rights that reading ``connector://resources`` through the fleet needs.
_DECLARATION_SCOPES = frozenset({"mcp:discover", "mcp:delegate"})
_LEASE_S = 600.0
_SEAM_TIMEOUT_S = 60.0
_READS_AT_ONCE = 8
#: The most checkpoints in one answer of the engine, which also bounds its bytes.
_CHECKPOINT_PAGE = 1000

#: The states of a checkpoint after a sync, also after one that failed.
_ENDED = frozenset({"completed", "partial", "failed"})
_ENDED_AT = "ended_at_ms"

logger = logging.getLogger(__name__)


@contextmanager
def _caller_session(caller: Any) -> Iterator[None]:
    """Bind the verified caller's session; the WorkItem seam reads it."""
    session = getattr(caller, "session", None)
    if session is None:
        yield
        return
    from arbora.security.session import use_session

    with use_session(session):
        yield


def _principal(caller: Any) -> str:
    """Whom the engine records for a request of this caller; empty without a session."""
    session = getattr(caller, "session", None)
    if session is None:
        return ""
    from arbora.security.anonymous import session_context

    return str(session_context(session)["principal"])


def _submitted_by(item: Mapping[str, Any], caller: Any) -> bool:
    """Whether the engine names this caller as the one who asked for the job."""
    named = item.get("submitter") or {}
    who = _principal(caller)
    return bool(who) and (named.get("principal"), named.get("tenant")) == (
        who,
        caller.tenant,
    )


def _require_fleet_scopes(caller: Any) -> None:
    """Name the rights a caller lacks to read what the connectors declare."""
    held = getattr(caller, "effective_scopes", None)
    missing = [] if held is None else sorted(_DECLARATION_SCOPES - set(held))
    if missing:
        raise OperationRefused("SCOPE_REQUIRED", {"missing_scopes": missing})


class _LoopBoundNamespace:
    """A sync view of an async engine namespace, for a call in a worker thread.

    The WorkItem seam (``arbora.work_items``) is synchronous; the served
    engine client is async. Each call runs on the serving loop while the
    worker thread waits for its result.
    """

    def __init__(self, namespace: Any, loop: asyncio.AbstractEventLoop) -> None:
        self._namespace = namespace
        self._loop = loop

    def __getattr__(self, name: str) -> Any:
        method = getattr(self._namespace, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            result = method(*args, **kwargs)
            if not inspect.isawaitable(result):
                return result
            return asyncio.run_coroutine_threadsafe(
                _awaited(result), self._loop
            ).result(_SEAM_TIMEOUT_S)

        return call


async def _awaited(value: Any) -> Any:
    return await value


class _SyncEngine:
    """The ``engine`` shape the WorkItem seam reads: one ``work_items``."""

    def __init__(self, client: Any, loop: asyncio.AbstractEventLoop) -> None:
        self.work_items = _LoopBoundNamespace(client.work_items, loop)


async def _seam(call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run one WorkItem seam call in a worker thread (contextvars carried)."""
    import functools

    import anyio

    return await anyio.to_thread.run_sync(functools.partial(call, *args, **kwargs))


def _split(source_id: str) -> tuple[str, str]:
    server, sep, source = source_id.partition("/")
    if not sep or not server or not source or "/" in source:
        raise OperationRefused(
            "NOT_FOUND", {"reason": "source id is <server>/<source>"}
        )
    return server, source


def _payload(result: Any) -> Any:
    """The JSON value of a fleet call result (structured content or the value)."""
    if isinstance(result, Mapping):
        for key in ("structured_content", "structuredContent", "result", "value"):
            if isinstance(result.get(key), Mapping):
                return result[key]
    return result


def _knowledge_ingest(client: Any, tenant: str) -> KnowledgeIngest:
    """The SDK ingest service over one engine client (``SourceIngest``).

    The transport carries the tenant: the contract check reads the tenant's
    accepted connector pack head.
    """
    return KnowledgeIngest(MedullaIngestTransport(client, tenant_id=tenant))


def _cancel_applied(answer: str) -> bool:
    """Whether the engine took the cancel; a running sync reads it before its next batch."""
    if answer == "missing":
        # The engine's answer for a job that is not this caller's to cancel.
        raise OperationRefused("NOT_FOUND", {"reason": "job is not yours to cancel"})
    return answer in ("cancelled", "in_flight")


class _ObservedIngest:
    """An ingest service that reports changed pipeline run statuses after each commit.

    The previous status map of each stream lives here, so one batch is compared with the
    batch before it (ARBORA-OPS-R960.5). Each record that brings no access list gets the
    readers of its source (ARBORA-OPS-R020.6.10). ``hold`` stops the sync before a batch
    when somebody cancelled its job. Every other call passes through.
    """

    def __init__(
        self,
        inner: Any,
        last: dict[tuple[str, str, str], dict[str, str]],
        tenant: str,
        readers: Sequence[str],
        hold: Callable[[], Awaitable[None]],
    ) -> None:
        self._hold = hold
        self._inner = inner
        self._last = last
        self._tenant = tenant
        self._readers = readers

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def submit(self, binding: Any, changes: Any) -> Any:
        await self._hold()
        changes = with_readers(changes, self._readers)
        receipt = await self._inner.submit(binding, changes)
        key = (self._tenant, str(binding.connector), str(binding.stream))
        changed, remembered = changed_runs(self._last.get(key, {}), changes.entities)
        self._last[key] = remembered
        emit_changes(changed)
        return receipt


def _checkpoint_namespace(person: str | None) -> str:
    """Where the common checkpoints are, or those of one person's own reads."""
    if person is None:
        return CHECKPOINT_NAMESPACE
    whose = hashlib.sha256(person.encode()).hexdigest()
    return f"{CHECKPOINT_NAMESPACE}.person.{whose}"


async def _still_allowed(caller: Any) -> None:
    """End a sync whose person lost a right since it began (ARBORA-IDENTITY-R009.8)."""
    try:
        await require_present_rights(getattr(caller, "session", None))
    except PermissionError:
        reason = "the person of this sync lost a right"
        raise SourceSyncError("rights_withdrawn", reason) from None


def _dated(state: SourceCheckpointState) -> SourceCheckpointState:
    """The state with the time at which its sync ended; as it is while a sync works."""
    if state.state not in _ENDED:
        return state
    ended = {**(state.last_report or {}), _ENDED_AT: int(time.time() * 1000)}
    return state.model_copy(update={"last_report": ended})


def _ended_at(state: SourceCheckpointState) -> int | None:
    """When the last sync ended; ``None`` before the first one."""
    return (state.last_report or {}).get(_ENDED_AT)


class _HostCheckpoints(KvSourceCheckpoints):
    """Source checkpoints in the key space of the host, where nobody else reads or writes.

    In the shared space an editor could move them, and the next run would then miss
    records (ARBORA-OPS-R918.76).

    A run with the connector's own credential moves the checkpoint of the source. A run
    with a person's credential sees what that person sees, so it has a checkpoint of its
    own: it would otherwise move the common one past records that it never saw.
    """

    def __init__(
        self, client: Any, as_host: Callable[[], Any], person: str | None
    ) -> None:
        super().__init__(client, namespace=_checkpoint_namespace(person), shared=False)
        self._as_host = as_host

    async def load(self, connector: str, source_id: str) -> Any:
        with self._as_host():
            return await super().load(connector, source_id)

    async def store(self, state: Any, version: int) -> int:
        with self._as_host():
            return await super().store(_dated(state), version)

    async def held(self) -> dict[str, bytes]:
        """Every stored checkpoint by its key, in the fewest answers of the engine."""
        from medulla.generated import storage

        found: dict[str, bytes] = {}
        request: dict[str, Any] = {
            "namespace": self._namespace,
            "prefix": checkpoint_key("", "").rstrip("/") + "/",
            "limit": _CHECKPOINT_PAGE,
        }
        while True:
            with self._as_host():
                answer = await storage.send_kv_scan(self._client, dict(request))
            page = storage.decode_kv_scan(answer)
            found.update((row.key, row.value) for row in page.entries)
            if not page.next_cursor:
                return found
            request["cursor"] = page.next_cursor


def _checkpoint_in(
    held: Mapping[str, bytes], connector: str, source_id: str
) -> SourceCheckpointState:
    """The state of one source among the stored checkpoints; a new one without any."""
    stored = held.get(checkpoint_key(connector, source_id))
    if stored is None:
        return SourceCheckpointState(connector=connector, source_id=source_id)
    try:
        return SourceCheckpointState.model_validate_json(stored)
    except ValidationError:
        reason = "the stored source checkpoint is not valid"
        raise SourceSyncError("checkpoint_state_unknown", reason) from None


class FleetSourceSession:
    """An SDK :class:`SourceSession` over the governed fleet gateway call path."""

    def __init__(self, fleet: Any, caller: Any, server: str) -> None:
        self._fleet = fleet
        self._caller = caller
        self._server = server

    async def tool_is_read_only(self, name: str) -> bool:
        # The gateway refuses any call whose admitted effect is not READ.
        return bool(name)

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> Any:
        try:
            result = await read_connector(
                self._fleet, self._caller, self._server, name, arguments
            )
        except Exception as failure:
            # The SDK reports only that the tool failed; the closed refusal code
            # and the exception class say why (never the message text).
            logger.warning(
                "source tool %s/%s failed: %s code=%s",
                self._server,
                name,
                type(failure).__name__,
                getattr(failure, "code", None),
            )
            raise
        return _payload(result)


def _job_kind_and_source(item: Mapping[str, Any]) -> tuple[IngestJobKind, str | None]:
    """A WorkItem's job kind and the source or target it names (ARBORA-OPS-R971)."""
    metadata = item.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    if item.get("kind") == SOURCE_SYNC_KIND:
        source = metadata.get("source_id")
        return "sync", str(source) if source else None
    target = metadata.get("target")
    kind = str(metadata.get("submission_kind") or "ingest")
    return cast(IngestJobKind, kind), str(target) if target else None


def _job_cause(item: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Why a job failed, and the engine's code for it."""
    if item.get("status") == "cancelled":
        return "cancelled", None
    return _parse_error_ref(item.get("error_ref"))


#: The status of a WorkItem as a job shows it. Any other word is unknown to this version.
_JOB_STATUS: Mapping[str, IngestJobStatus] = MappingProxyType(
    {
        "submitted": "queued",
        "ready": "queued",
        "leased": "running",
        "running": "running",
        "succeeded": "completed",
        "failed": "failed",
        "cancelled": "failed",
        "dead_letter": "failed",
    }
)


def _job_times(item: Mapping[str, Any], status: str) -> tuple[int | None, int | None]:
    """Creation time, and finish time only once the job is completed or failed."""

    def millis(value: Any) -> int | None:
        return value if type(value) is int and value >= 0 else None

    done = status in ("completed", "failed")
    return millis(item.get("created_at_ms")), (
        millis(item.get("updated_at_ms")) if done else None
    )


@lru_cache(maxsize=512)
def _sources_in(declaration: str) -> IngestSourceDeclaration:
    """The sources in one text; a list reads the same texts of the whole fleet again."""
    return IngestSourceDeclaration.model_validate(parse_declaration(declaration))


def _only(servers: Mapping[str, Any], one: str) -> list[str]:
    """The names of all the servers in order, or only the one that is asked for."""
    return sorted(servers.keys() & {one} if one else servers)


class _Declarations(NamedTuple):
    """What the connected servers declare, and which of them did not say it."""

    of: dict[str, IngestSourceDeclaration]
    unavailable: tuple[str, ...]

    def get(self, server: str) -> IngestSourceDeclaration | None:
        """What this server declares; a refusal when it did not answer."""
        if server in self.unavailable:
            reason = "the connector does not answer"
            raise OperationRefused("UNAVAILABLE", {"reason": reason, "server": server})
        return self.of.get(server)


class ConnectorIngestRunner:
    """The ``ingest_runner`` service for declared connector sources.

    Args:
        fleet: The governed fleet gateway (``LateFleetGateway``).
        data_client: ``tenant -> client`` on the tenant graph (SourceIngest, KV).
        control_client: ``tenant -> client`` on the control graph (WorkItems).
        readers_of: ``server -> readers`` of the records its sources bring.
    """

    def __init__(
        self,
        *,
        fleet: Any,
        data: Any,
        control: Any,
        ingest_for: Callable[[Any, str], Any] | None = None,
        contract_for: Callable[[Any, str, str], Awaitable[ContractSource]]
        | None = None,
        readers_of: ReadersOf = administrators_only,
        work_session: Callable[[], Any] | None = None,
        per_person: Callable[[str], bool] = for_each_person,
        not_known: Callable[[], Iterable[str]] = tuple,
    ) -> None:
        """``data`` and ``control`` are views of the tenant's two graphs.

        They send each request for the session around it, so the runner says for each
        step whether the caller or the host asks. ``per_person`` says whether a server
        is called with the caller's credential; without it every server counts as one.
        ``not_known`` names the connectors whose pack arbora does not have yet.
        """
        self._per_person = per_person
        self._not_known = not_known
        self._fleet = fleet
        self._readers_of = readers_of
        self._data = data
        self._control_view = control
        self._work_session = work_session
        self._ingest_for = ingest_for or _knowledge_ingest
        self._contract_for = contract_for or accepted_contract_source
        self._last_runs: dict[tuple[str, str, str], dict[str, str]] = {}

    async def _declarations(self, caller: Any, only: str = "") -> _Declarations:
        """Each fleet server's declaration, or that of ``only`` one server.

        It is in the pack that the engine admitted. Only a server without such a pack
        is asked for its ``connector://resources``.
        """
        _require_fleet_scopes(caller)
        held = await self._fleet.declarations(caller)
        servers = _only(held, only)
        # At once: several silent servers then cost one time limit, not one each.
        slots = asyncio.Semaphore(_READS_AT_ONCE)

        async def read(server: str) -> IngestSourceDeclaration | None:
            async with slots:
                return await self._declaration_of(caller, server, held[server])

        answers = await asyncio.gather(*(read(server) for server in servers))
        read_of = dict(zip(servers, answers, strict=True))
        return _Declarations(
            {server: found for server, found in read_of.items() if found is not None},
            tuple(server for server, found in read_of.items() if found is None),
        )

    async def _declaration_of(
        self, caller: Any, server: str, held: str | None
    ) -> IngestSourceDeclaration | None:
        """What one server declares; ``None`` when it does not answer or cannot be read."""
        try:
            return _sources_in(held or await self._asked(caller, server))
        except Exception:
            logger.warning("the sources of %s are not known", server, exc_info=True)
            return None

    async def _asked(self, caller: Any, server: str) -> str:
        """What the server itself says it declares."""
        read = await self._fleet.resources_read(
            caller, server=server, uri=RESOURCES_URI
        )
        return str(_payload(read).get("text") or "{}")

    async def sources_of(self, caller: Any, server: str) -> list[str]:
        """The ids of the sources that one server declares; none when it does not answer."""
        declared = (await self._declarations(caller, server)).of.get(server)
        return [] if declared is None else [spec.source_id for spec in declared.sources]

    async def _declared(self, caller: Any, source_id: str) -> tuple[Any, Any]:
        server, source = _split(source_id)
        declaration = (await self._declarations(caller, server)).get(server)
        spec = None if declaration is None else declaration.source(source)
        if declaration is None or spec is None:
            raise OperationRefused("NOT_FOUND", {"reason": "source is not declared"})
        return declaration, spec

    def _checkpoints(self, server: str, caller: Any) -> _HostCheckpoints:
        """The checkpoints that a run of this caller at the server reads and moves."""
        person = _principal(caller) if self._per_person(server) else None
        return _HostCheckpoints(self._data, self._as_host, person)

    async def _records(
        self, tenant: str, declared: Mapping[str, Any], caller: Any
    ) -> dict[str, list[IngestSourceRecord]]:
        """The sources of each server with what the engine holds about them.

        One question for the common checkpoints and one for the person's own, however
        many sources there are.
        """
        with _caller_session(caller):
            held = {
                personal: await self._checkpoints(server, caller).held()
                for personal, server in {
                    self._per_person(server): server
                    for server, declaration in declared.items()
                    if declaration.sources
                }.items()
            }
        connections = self._fleet.connection_states(caller)
        return {
            server: [
                self._record(
                    tenant,
                    server,
                    declaration.connector,
                    spec,
                    _checkpoint_in(
                        held[self._per_person(server)],
                        declaration.connector,
                        spec.source_id,
                    ),
                    connections.get(server),
                )
                for spec in declaration.sources
            ]
            for server, declaration in sorted(declared.items())
        }

    @staticmethod
    def _record(
        tenant: str,
        server: str,
        connector: str,
        spec: Any,
        state: Any,
        connection: str | None,
    ) -> IngestSourceRecord:
        return IngestSourceRecord(
            source_id=f"{server}/{spec.source_id}",
            tenant=tenant,
            state=(
                IngestSourceState.ERROR
                if state.state == "failed"
                else IngestSourceState.ACTIVE
            ),
            connector=connector,
            record_type=spec.record_type,
            incremental=spec.incremental,
            cursor=state.cursor,
            records=state.records,
            last_job_id=state.last_job_id,
            sync_state=state.state,
            sync_reason=(state.last_report or {}).get("reason"),
            sync_engine_code=(state.last_report or {}).get("engine_code"),
            connector_state=connection,
            synced_at_ms=_ended_at(state),
        )

    async def list_sources(
        self, *, tenant: str, caller: Any = None
    ) -> IngestSourceInventory:
        declarations = await self._declarations(caller)
        records = await self._records(tenant, declarations.of, caller)
        return IngestSourceInventory(
            sources=tuple(chain.from_iterable(records.values())),
            unavailable=self._not_told(declarations),
        )

    def _not_told(self, declarations: _Declarations) -> tuple[str, ...]:
        """The connectors whose sources nobody knows now; a list without them is not empty."""
        unknown = {*declarations.unavailable, *self._not_known()}
        return tuple(sorted(unknown - declarations.of.keys()))

    async def get_source_status(
        self, *, tenant: str, source_id: str, caller: Any = None
    ) -> IngestSourceRecord:
        declaration, spec = await self._declared(caller, source_id)
        server = _split(source_id)[0]
        checkpoints = self._checkpoints(server, caller)
        with _caller_session(caller):
            state, _ = await checkpoints.load(declaration.connector, spec.source_id)
        connection = self._fleet.connection_states(caller).get(server)
        return self._record(
            tenant, server, declaration.connector, spec, state, connection
        )

    async def sync_source(
        self,
        *,
        tenant: str,
        source_id: str,
        mode: str,
        idempotency_key: str,
        caller: Any = None,
    ) -> IngestSyncReceipt:

        declaration, spec = await self._declared(caller, source_id)
        from arbora.core.work_item_errors import WorkItemBackendUnavailable

        try:
            with _caller_session(caller):
                return await self._run(
                    declaration, spec, tenant, source_id, mode, idempotency_key, caller
                )
        except WorkItemBackendUnavailable as exc:
            raise OperationRefused("UNAVAILABLE", {"reason": str(exc)}) from exc

    async def _store_job(
        self,
        control: _SyncEngine,
        key: str,
        tenant: str,
        metadata: dict[str, Any],
    ) -> tuple[str, bool]:
        """Store the sync job as the caller, whom the engine records as its submitter."""
        from arbora import work_items

        return await _seam(
            work_items.submit_work_item_atomic,
            control,
            kind=SOURCE_SYNC_KIND,
            idempotency_key=key,
            tenant=tenant,
            description=f"sync {metadata['source_id']}",
            metadata=metadata,
        )

    def _holder(
        self, control: _SyncEngine, item_id: str, claim: Mapping[str, Any], caller: Any
    ) -> Callable[[], Awaitable[None]]:
        """Renews the lease of a running sync, and ends the sync when it may not go on."""
        from arbora import work_items

        async def hold() -> None:
            state = await self._of_host(
                work_items.renewal, control, item_id, claim, lease_ttl_s=_LEASE_S
            )
            if state != "held":
                raise SourceSyncError(state, "the job of this sync does not go on")
            await _still_allowed(caller)

        return hold

    async def _of_host(
        self, call: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        """One step of a sync job as the host, which works on it for its submitter.

        The claim names the submitter, and the engine compares. The records are sent as
        the person (ARBORA-OPS-R020.6.2).
        """
        with self._as_host():
            return await _seam(call, *args, **kwargs)

    async def _run(
        self,
        declaration: Any,
        spec: Any,
        tenant: str,
        source_id: str,
        mode: str,
        idempotency_key: str,
        caller: Any,
    ) -> IngestSyncReceipt:
        from arbora import work_items

        server = _split(source_id)[0]
        control = self._control()
        key = hashlib.sha256(
            f"{source_id}|{mode}|{_principal(caller)}|{idempotency_key}".encode()
        ).hexdigest()
        metadata = {"source_id": source_id, "mode": mode}
        item_id, created = await self._store_job(control, key, tenant, metadata)
        if not created:
            current = await _seam(work_items.get_work_item, control, item_id) or {}
            return self._receipt(
                item_id, source_id, tenant, mode, current.get("status")
            )
        claim = await self._of_host(
            work_items.claim_specific,
            control,
            item_id,
            token=f"arbora-ingest-{uuid.uuid4().hex}",
            lease_ttl_s=_LEASE_S,
            submitter=_principal(caller),
        )
        if claim is None:
            return self._receipt(item_id, source_id, tenant, mode, "ready")
        client = self._data
        watch = ContractWatch(self._ingest_for(client, tenant))
        try:
            report = await self._sync(
                client,
                tenant,
                declaration,
                spec,
                ingest=_ObservedIngest(
                    watch,
                    self._last_runs,
                    tenant,
                    self._readers_of(server),
                    self._holder(control, item_id, claim, caller),
                ),
                server=server,
                session=FleetSourceSession(self._fleet, caller, server),
                checkpoints=self._checkpoints(server, caller),
                mode=mode,
                job_id=item_id,
            )
        except SourceSyncError as exc:
            # The receipt carries only the reason code; keep the cause visible
            # (tool name and exception type, never arguments or results).
            logger.warning("source sync %s failed: %s: %s", source_id, exc.reason, exc)
            await self._of_host(
                work_items.commit_result,
                control,
                item_id,
                claim,
                outcome="failed",
                error_ref=_error_ref(exc.reason, None),
            )
            return self._receipt(
                item_id,
                source_id,
                tenant,
                mode,
                "failed",
                reason=exc.reason,
                detail=refusal_detail(exc),
            )
        outcome = "failed" if report.state == "failed" else "succeeded"
        reason, refused = watch.reason_of(report)
        if outcome == "failed":
            # ARBORA-OPS-R020.6.8: a failed run names its cause, never a payload.
            logger.warning(
                "source sync %s failed: reason=%s engine_code=%s records_seen=%d %s",
                source_id,
                reason,
                report.engine_code,
                report.records_seen,
                refused,
            )
        await self._of_host(
            work_items.commit_result,
            control,
            item_id,
            claim,
            outcome=outcome,
            result_ref=f"ingest-source:{report.state}:{report.submitted}",
            error_ref=_error_ref(reason, report.engine_code),
        )
        return self._receipt(
            item_id,
            source_id,
            tenant,
            mode,
            outcome,
            reason=reason,
            engine_code=report.engine_code,
            detail=refused,
        )

    async def _sync(
        self,
        client: Any,
        tenant: str,
        declaration: IngestSourceDeclaration,
        spec: Any,
        *,
        ingest: Any,
        server: str,
        session: FleetSourceSession,
        checkpoints: _HostCheckpoints,
        mode: str,
        job_id: str,
    ) -> SourceSyncReport:
        """Run one claimed sync, if the engine has accepted a pack to judge it by."""
        connector = declaration.connector
        try:
            contract = await self._contract_for(client, tenant, connector)
        except SourceSyncError as exc:
            await show_refused_sync(
                checkpoints, connector, spec.source_id, job_id, exc.reason
            )
            raise
        runner = SourceSyncRunner(
            connector=connector,
            server=server,
            session=session,
            ingest=ingest,
            checkpoints=checkpoints,
            contract=contract,
        )
        return await runner.sync(spec, mode=mode, job_id=job_id)

    @staticmethod
    def _receipt(
        item_id: str,
        source_id: str,
        tenant: str,
        mode: str,
        status: Any,
        *,
        reason: str | None = None,
        engine_code: str | None = None,
        detail: str | None = None,
    ) -> IngestSyncReceipt:
        word = str(status)
        return IngestSyncReceipt.model_validate(
            {
                "job_id": item_id,
                "source_id": source_id,
                "tenant": tenant,
                "mode": "full" if mode == "full" else "incremental",
                "status": _JOB_STATUS.get(word, word),
                "reason": reason,
                "engine_code": engine_code,
                "detail": detail,
            }
        )

    async def index_repository(self, **_: Any) -> Any:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "repository indexing is not composed"}
        )

    async def list_packs(
        self, *, tenant: str, caller: Any = None
    ) -> IngestPackInventory:
        """One pack per connector server that declares ingest sources.

        A pack is in ``error`` when any of its sources is, else ``active``.
        """
        declarations = await self._declarations(caller)
        packs = []
        connections = self._fleet.connection_states(caller)
        sources = await self._records(tenant, declarations.of, caller)
        for server, records in sources.items():
            failed = any(record.state == IngestSourceState.ERROR for record in records)
            packs.append(
                IngestPackRecord(
                    pack_id=server,
                    tenant=tenant,
                    state=(
                        IngestSourceState.ERROR if failed else IngestSourceState.ACTIVE
                    ),
                    connector_state=connections.get(server),
                )
            )
        return IngestPackInventory(
            packs=tuple(packs), unavailable=self._not_told(declarations)
        )

    @staticmethod
    def _job_record(
        tenant: str, job_id: str, item: Mapping[str, Any]
    ) -> IngestJobRecord:
        """One WorkItem as a job record: its kind, source, state and times (ARBORA-OPS-R971)."""
        word = str(item.get("status", ""))
        status = _JOB_STATUS.get(word, word)
        kind, source = _job_kind_and_source(item)
        created, finished = _job_times(item, status)
        reason, engine_code = _job_cause(item)
        return IngestJobRecord.model_validate(
            {
                "job_id": job_id,
                "tenant": tenant,
                "status": status,
                "source_id": source,
                "kind": kind,
                "created_at_ms": created,
                "finished_at_ms": finished,
                "reason": reason,
                "engine_code": engine_code,
            }
        )

    @contextmanager
    def _as_host(self) -> Iterator[None]:
        """Send as the host: the work on a job, and the checkpoint of a source."""
        if self._work_session is None:
            yield
            return
        from arbora.security.session import use_session

        with use_session(self._work_session()):
            yield

    def _control(self) -> _SyncEngine:
        return _SyncEngine(self._control_view, asyncio.get_running_loop())

    async def _ingest_job(self, job_id: str, caller: Any) -> dict[str, Any]:
        """The ingest job of this id as the caller may see it, never other work."""
        from arbora import work_items

        with _caller_session(caller):
            item = await _seam(
                work_items.get_work_item, self._control(), job_id, submitter=True
            )
        if item is None or item.get("kind") not in _JOB_KINDS:
            raise OperationRefused("NOT_FOUND", {"reason": "job is not known"})
        return item

    async def submit_ingest(
        self,
        *,
        tenant: str,
        kind: str,
        target: str,
        options: Mapping[str, str],
        idempotency_key: str,
        caller: Any = None,
    ) -> IngestSubmissionReceipt:
        """Queue one submission as a durable engine WorkItem for the ingest worker."""
        from arbora import work_items

        key = hashlib.sha256(
            f"{kind}|{target}|{sorted(options.items())}|{idempotency_key}".encode()
        ).hexdigest()
        control = self._control()
        try:
            with _caller_session(caller):
                item_id, _ = await _seam(
                    work_items.submit_work_item_atomic,
                    control,
                    kind=SUBMISSION_KIND,
                    idempotency_key=key,
                    tenant=tenant,
                    description=f"{kind} {target}"[:256],
                    metadata={"submission_kind": kind, "target": target, **options},
                )
        except WorkItemBackendUnavailable as exc:
            raise OperationRefused("UNAVAILABLE", {"reason": str(exc)}) from exc
        return IngestSubmissionReceipt(
            job_id=item_id,
            tenant=tenant,
            kind=cast(IngestSubmissionKind, kind),
            status="queued",
        )

    async def list_jobs(
        self,
        *,
        tenant: str,
        cursor: str | None = None,
        limit: int = 50,
        caller: Any = None,
    ) -> IngestJobInventory:
        from arbora import work_items

        control = self._control()
        jobs: list[IngestJobRecord] = []
        next_cursor = None
        with _caller_session(caller):
            for kind in (SOURCE_SYNC_KIND, SUBMISSION_KIND):
                page = await _seam(
                    work_items.list_work_items,
                    control,
                    kind=kind,
                    cursor=cursor if kind == SOURCE_SYNC_KIND else None,
                    limit=limit,
                )
                next_cursor = next_cursor or page.get("next_cursor")
                jobs.extend(
                    self._job_record(tenant, str(it["work_item_id"]), it)
                    for it in page["items"]
                )
        return IngestJobInventory(jobs=tuple(jobs), next_cursor=next_cursor)

    async def cancel_job(
        self, *, tenant: str, job_id: str, caller: Any = None
    ) -> IngestJobControlReceipt:
        from arbora import work_items

        await self._ingest_job(job_id, caller)
        control = self._control()
        with _caller_session(caller):
            answer = await _seam(work_items.request_cancel, control, job_id)
        applied = _cancel_applied(answer)
        return IngestJobControlReceipt(
            job_id=job_id, tenant=tenant, action="cancel", applied=applied
        )

    def _who_prioritizes(
        self, item: Mapping[str, Any], caller: Any
    ) -> AbstractContextManager[None]:
        """The host for the submitter of the job, else the caller.

        The engine gives nobody a right on the records of the queue for an own job alone.
        Anybody else needs that right, as an administrator has it.
        """
        own = _submitted_by(item, caller)
        return self._as_host() if own else _caller_session(caller)

    async def prioritize_job(
        self, *, tenant: str, job_id: str, bucket: int, caller: Any = None
    ) -> IngestJobControlReceipt:
        from arbora import work_items

        item = await self._ingest_job(job_id, caller)
        control = self._control()
        with self._who_prioritizes(item, caller):
            applied = await _seam(
                work_items.set_priority_bucket, control, job_id, bucket=bucket
            )
        return IngestJobControlReceipt(
            job_id=job_id, tenant=tenant, action="prioritize", applied=bool(applied)
        )

    async def get_job_status(
        self, *, tenant: str, job_id: str, caller: Any = None
    ) -> IngestJobRecord:
        return self._job_record(tenant, job_id, await self._ingest_job(job_id, caller))
