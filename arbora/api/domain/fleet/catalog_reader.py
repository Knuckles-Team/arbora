"""Typed medulla fleet-catalog read and join seam.

``RegisterServer``-backed ``:Server`` rows in ``__commons__`` answer which
servers are live. ``AgentComponent.Search`` / ``Current`` / ``Content`` answer
what those servers provide. This module joins those two authorities without
an SQL, change-envelope, static-file, or live-probe fallback.

The protocol is Arbora's narrow application boundary over medulla's
generated ``AgentComponent`` and registered-server read contracts.  Concrete
wire DTOs remain owned by medulla and are translated only by the
composition-root adapter.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import Counter
from collections.abc import (
    AsyncIterator,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial
from typing import Any, Final, Literal, Protocol, cast

from arbora.api.domain.fleet.catalog_copy import CatalogCopy
from arbora.api.domain.fleet.catalog_faults import (
    FaultyRecord,
    FleetCatalogIntegrityError,
    SkippedComponent,
    damaged_servers,
    describe,
)
from arbora.api.domain.fleet.mcp_resource_reconciliation import (
    ReconciliationReceipt,
    require_reconciled_for_swap,
)
from arbora.core.environment import read_env

logger = logging.getLogger(__name__)

COMMONS_GRAPH: Final = "__commons__"
SERVER_QUERY_SOURCE: Final = "RegisterServer:ServerQuery"
COMPONENT_SEARCH_SOURCE: Final = "AgentComponent.Search"
COMPONENT_CONTENT_SOURCE: Final = "AgentComponent.Content"

ComponentKind = Literal["mcp_server", "tool", "skill", "mcp_prompt", "mcp_resource"]
FLEET_COMPONENT_KINDS: Final[tuple[ComponentKind, ...]] = (
    "mcp_server",
    "tool",
    "skill",
    "mcp_prompt",
    "mcp_resource",
)


@dataclass(frozen=True, slots=True)
class ReadContext:
    """Verified EG identity whose exact binding every read must carry."""

    tenant_id: str
    principal_id: str
    agent_id: str
    audience: str
    policy_version: str


@dataclass(frozen=True, slots=True)
class ReadReceipt:
    """Context and source provenance attached to one port response."""

    context: ReadContext
    source: str
    graph: str


@dataclass(frozen=True, slots=True)
class ServerRegistration:
    """One live ``RegisterServer``-owned ``:Server`` projection."""

    server_id: str
    name: str
    url: str
    resources: tuple[tuple[str, str], ...]
    registered_at_ms: int
    last_heartbeat_ms: int
    lease_expires_at_ms: int


@dataclass(frozen=True, slots=True)
class ServerPage:
    """One bounded page from the ``__commons__`` server query."""

    entries: tuple[ServerRegistration, ...]
    next_cursor: Any | None
    observed_at_ms: int
    total_live: int
    registry_revision: int
    registry_digest: str
    receipt: ReadReceipt


@dataclass(frozen=True, slots=True)
class ComponentPin:
    """Pinned identity used by MCP-origin component provenance."""

    component_id: str
    kind: ComponentKind
    definition_digest: str


class ComponentLifecycle(StrEnum):
    """Whether a catalog component entry is current (the engine's library lifecycle)."""

    PUBLISHED = "published"
    RETIRED = "retired"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True, slots=True)
class ComponentRecord:
    """Normalized current AgentComponent entry needed by fleet consumers."""

    component_id: str
    kind: ComponentKind
    server_name: str
    upstream_name: str
    summary: str
    tenant_id: str
    entry_revision: int
    definition_digest: str
    content_digest: str
    lifecycle: ComponentLifecycle
    provenance_server: ComponentPin | None
    #: A tool's MCP behaviour hints as the engine records them in its tool
    #: facts (``readOnlyHint`` and so on); ``None`` for other kinds
    #: (ARBORA-FLEET-R072).
    tool_hints: Mapping[str, bool] | None = None
    #: What the engine serves the content as.
    media_type: str = "application/octet-stream"

    @property
    def proof(self) -> str:
        """What the record says about a use, as one digest (ARBORA-FLEET-R101.41.1)."""
        said = [
            self.component_id,
            self.kind,
            self.definition_digest,
            self.content_digest,
            sorted((self.tool_hints or {}).items()),
        ]
        return hashlib.sha256(json.dumps(said).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ComponentSearchRequest:
    """Exact shape arbora needs from pending kind-only EG search."""

    tenant_id: str
    kinds: tuple[ComponentKind, ...]
    limit: int
    cursor: Any | None = None
    #: Page one server's components, or one named component, without reading
    #: content (ARBORA-FLEET-R073). Needs the engine search filters; a pinned
    #: engine without them refuses ``UNAVAILABLE`` (``require_component_search_filters``).
    server_name: str | None = None
    upstream_name: str | None = None


@dataclass(frozen=True, slots=True)
class ComponentPage:
    """One bounded AgentComponent.Search page."""

    entries: tuple[ComponentRecord, ...]
    next_cursor: Any | None
    receipt: ReadReceipt
    #: Fleet records of this page that could not be read, each with its reason.
    skipped: tuple[SkippedComponent, ...] = ()


@dataclass(frozen=True, slots=True)
class ComponentContent:
    """AgentComponent.Content result pinned to one exact revision."""

    component_id: str
    entry_revision: int
    definition_digest: str
    content_digest: str
    media_type: str
    body: bytes
    receipt: ReadReceipt


@dataclass(frozen=True, slots=True)
class CatalogComponent:
    """A current component and its verified engine-owned content."""

    entry: ComponentRecord
    content: ComponentContent


@dataclass(frozen=True, slots=True)
class CatalogServer:
    """A current server component plus its optional live registration."""

    registration: ServerRegistration | None
    component: ComponentRecord
    content: ComponentContent
    provides: tuple[CatalogComponent, ...]


@dataclass(frozen=True, slots=True)
class CatalogGeneration:
    """The engine catalog generation a published catalog was read at.

    ``digest`` is the SHA-256 (64 lowercase hex characters) of the sorted item
    digests, so two replicas holding the same items agree on it.
    """

    tenant: str
    generation: int
    digest: str

    def __post_init__(self) -> None:
        if not self.tenant:
            raise ValueError("a catalog generation names its tenant")
        if isinstance(self.generation, bool) or self.generation < 0:
            raise ValueError("a catalog generation is a non-negative integer")
        if len(self.digest) != 64 or any(
            c not in "0123456789abcdef" for c in self.digest
        ):
            raise ValueError("a catalog digest is 64 lowercase hex characters")


def _skipped(entry: ComponentRecord, reason: str) -> SkippedComponent:
    return SkippedComponent(
        entry.component_id,
        entry.kind,
        entry.server_name,
        reason,
        name=entry.upstream_name,
    )


def _log_skipped(skipped: Sequence[SkippedComponent]) -> None:
    if skipped:
        logger.warning(
            "fleet catalog left out %d faulty record(s): %s",
            len(skipped),
            describe(skipped),
        )


def _require_tenant(entry: ComponentRecord, context: ReadContext) -> None:
    """Another tenant's record is not one bad record: the answer crossed the tenant."""
    if entry.tenant_id != context.tenant_id:
        raise FleetCatalogIntegrityError(
            f"component {entry.component_id!r} belongs to another tenant"
        )


def catalog_digest(components: Iterable[ComponentRecord]) -> str:
    """SHA-256 of the sorted per-item digests of ``components``."""
    items = sorted(
        hashlib.sha256(
            f"{c.component_id}\n{c.definition_digest}\n{c.content_digest}".encode()
        ).hexdigest()
        for c in components
    )
    return hashlib.sha256("\n".join(items).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class FleetCatalog:
    """Tenant-bound joined view for loader, REST, and MCP adapters.

    ``unadmitted`` names live registrations without a current ``mcp_server``
    component. The catalog skips them. Onboarding admits them later.
    ``skipped`` names the records that could not be served, with their connector: such a
    connector is not one without a record.
    ``generation`` stamps the snapshot with the engine catalog generation.
    """

    context: ReadContext
    servers: tuple[CatalogServer, ...]
    unadmitted: tuple[str, ...] = ()
    generation: CatalogGeneration | None = None
    skipped: tuple[SkippedComponent, ...] = ()


class ReplicaState(StrEnum):
    """How far one replica's catalog generation is from the engine's."""

    CONVERGED = "converged"
    CONVERGING = "converging"
    DEGRADED = "degraded"


#: The reason a replica reports once it has been behind the engine too long.
CATALOG_GENERATION_BEHIND: Final = "catalog_generation_behind"
CONVERGENCE_TIMEOUT_KEY: Final = "ARBORA_REPLICA_CONVERGENCE_TIMEOUT_S"
CONVERGENCE_TIMEOUT_DEFAULT_S: Final = 30.0
CONVERGENCE_TIMEOUT_BOUNDS_S: Final = (1.0, 600.0)
RECEIPT_MAX_AGE_KEY: Final = "ARBORA_MCP_RESOURCES_RECEIPT_MAX_AGE_MS"
RECEIPT_MAX_AGE_DEFAULT_MS: Final = 300_000
RECEIPT_MAX_AGE_BOUNDS_MS: Final = (1_000, 3_600_000)


def _bounded_setting(key: str, default: float, bounds: tuple[float, float]) -> float:
    """A configured number inside ``bounds``; out of range is refused, not clamped."""
    value = float(read_env(key, default))
    low, high = bounds
    if not low <= value <= high:
        raise ValueError(f"{key} must be between {low:g} and {high:g}")
    return value


def convergence_timeout_s() -> float:
    return _bounded_setting(
        CONVERGENCE_TIMEOUT_KEY,
        CONVERGENCE_TIMEOUT_DEFAULT_S,
        CONVERGENCE_TIMEOUT_BOUNDS_S,
    )


def receipt_max_age_ms() -> int:
    return int(
        _bounded_setting(
            RECEIPT_MAX_AGE_KEY,
            RECEIPT_MAX_AGE_DEFAULT_MS,
            RECEIPT_MAX_AGE_BOUNDS_MS,
        )
    )


@dataclass(frozen=True, slots=True)
class GenerationStatus:
    """One replica's active generation, the engine's, and the convergence state."""

    replica: str
    state: ReplicaState
    reason: str | None
    active: CatalogGeneration | None
    engine_generation: int


def generation_payload(status: GenerationStatus) -> dict[str, Any]:
    """The wire form of one replica's generation and convergence state."""

    active = status.active
    return {
        "replica": status.replica,
        "state": status.state.value,
        "reason": status.reason,
        "generation": None
        if active is None
        else {
            "tenant": active.tenant,
            "generation": active.generation,
            "digest": active.digest,
        },
        "engine_generation": status.engine_generation,
    }


class FleetCatalogReadPort(Protocol):
    """One long-lived EG client adapter used by ``FleetCatalogReader``.

    The eventual adapter owns one ``MedullaClient`` instance. Its
    server method queries only ``__commons__`` ``:Server`` rows written by
    ``RegisterServer``; the others map 1:1 to AgentComponent operations.
    """

    async def read_context(self) -> ReadContext: ...

    async def query_registered_servers(
        self, graph: str, _limit: int, cursor: Any | None, /
    ) -> ServerPage: ...

    async def search_components(
        self, _request: ComponentSearchRequest, /
    ) -> ComponentPage: ...

    async def component_content(
        self, *, tenant_id: str, component_id: str, entry_revision: int
    ) -> ComponentContent: ...

    async def reconciliation_receipt(self) -> ReconciliationReceipt | None: ...

    async def standing(self, server: str, part: tuple[str, str], /) -> Any: ...


class BodySource(Protocol):
    """Component bodies by their digest that need no read from the engine."""

    def get(self, digest: str, /) -> bytes | None: ...

    async def load(self) -> None: ...

    def served(self, bodies: dict[str, bytes], /) -> None: ...

    async def save(self) -> None: ...


class FleetCatalogSource(Protocol):
    """A composed authority capable of returning one verified fleet view."""

    async def read(self, *, fresh: bool = False) -> FleetCatalog: ...


_MAX_CACHED_SNAPSHOTS: Final = 64
#: Whose authority a snapshot was read under, and which kinds it holds.
type _CopyKey = tuple[ReadContext, tuple[ComponentKind, ...]]
_MAX_CACHED_CONTENTS: Final = 50_000


class ListingSource(Protocol):
    """The kept list of components (ARBORA-FLEET-R067.4)."""

    #: Set when the engine's own record of a tool says something else.
    doubted: bool

    def entries(
        self, read: Callable[[str | None], AsyncIterator[ComponentPage]], /
    ) -> AsyncIterator[ComponentPage | tuple[ComponentRecord, ...]]: ...

    async def save(self) -> None: ...


class _NoBodies:
    """The body source of a reader that has none: every body comes from the engine."""

    def get(self, _digest: str, /) -> bytes | None:
        return None

    async def load(self) -> None:
        return None

    def served(self, _bodies: dict[str, bytes], /) -> None:
        return None

    async def save(self) -> None:
        return None


_NO_BODIES: Final = _NoBodies()


class _NoListing:
    """The list of a reader that keeps none: every read lists everything."""

    doubted = False

    def entries(
        self, read: Callable[[str | None], AsyncIterator[ComponentPage]], /
    ) -> AsyncIterator[ComponentPage | tuple[ComponentRecord, ...]]:
        return read(None)

    async def save(self) -> None:
        return None


def _listing_or_none(listing: ListingSource | None) -> ListingSource:
    return listing or _NoListing()


def forget_snapshots(source: Any) -> None:
    """Have a catalog source read again; one that keeps no snapshot has none to drop."""
    forget = getattr(source, "forget", None)
    if forget is not None:
        forget()


def _bodies_of(catalog: FleetCatalog) -> dict[str, bytes]:
    return {
        content.content_digest: content.body
        for server in catalog.servers
        for content in (server.content, *(item.content for item in server.provides))
    }


class FleetCatalogReader:
    """Read and verify one complete Medulla-native fleet catalog snapshot."""

    def __init__(
        self,
        port: FleetCatalogReadPort,
        *,
        # The bound stops a non-terminating cursor, not a large fleet: one tool
        # per API operation puts a real fleet above 8,192 components, so the
        # default admits the validated maximum of 256 x 256 (ARBORA-FLEET-R026.1).
        page_size: int = 256,
        max_pages: int = 256,
        snapshot_ttl_s: float = 0.0,
        replica: str = "local",
        clock: Callable[[], float] = time.monotonic,
        bodies: BodySource = _NO_BODIES,
        listing: ListingSource | None = None,
    ) -> None:
        if page_size < 1 or page_size > 256:
            raise ValueError("page_size must be between 1 and 256")
        if max_pages < 1 or max_pages > 256:
            raise ValueError("max_pages must be between 1 and 256")
        if snapshot_ttl_s < 0:
            raise ValueError("snapshot_ttl_s must not be negative")
        self._port = port
        # Bodies this process has already, by their own digest (ARBORA-FLEET-R067.1).
        self._bodies = bodies
        self._listing = _listing_or_none(listing)
        self._page_size = page_size
        self._max_pages = max_pages
        # A full read is one EG round trip per component whose body this process does
        # not have yet (thousands on a real fleet). One governed fleet.call admits its item several
        # times, so without reuse it outlived the caller's 300 s bearer. A
        # verified snapshot is reused per exact ReadContext (principal-bound)
        # for ``snapshot_ttl_s``; content is reused per immutable revision.
        self._snapshot_ttl_s = float(snapshot_ttl_s)
        self._cache_lock = threading.Lock()
        # One copy per context and set of kinds, each renewed by one read at a time that
        # belongs to the reader and to no caller (ARBORA-FLEET-R067.3).
        self._copies: dict[_CopyKey, CatalogCopy[FleetCatalog]] = {}
        self._contents: dict[tuple[Any, ...], ComponentContent] = {}
        # The one published generation (ARBORA-FLEET-R051.2): replaced only by
        # ``publish_generation``, whole, so a read never sees two generations.
        self._replica = replica
        self._clock = clock
        self._published: FleetCatalog | None = None
        self._behind_since: float | None = None

    @property
    def published(self) -> FleetCatalog | None:
        """The last-known-good published catalog, or ``None`` before the first."""
        return self._published

    def publish_generation(
        self,
        candidate: FleetCatalog,
        receipt: ReconciliationReceipt | None,
        *,
        now_ms: int,
        max_age_ms: int | None = None,
    ) -> FleetCatalog:
        """Swap ``candidate`` in as the active generation, once the guard passes.

        The receipt is the engine's (ARBORA-MCP-RESOURCES-R002); nothing here
        issues one. A refusal raises ``PublicationRefusedError`` carrying the
        typed result and leaves the last-known-good generation active.
        """
        generation = candidate.generation
        if generation is None:
            raise FleetCatalogIntegrityError(
                "a candidate catalog carries no generation"
            )
        require_reconciled_for_swap(
            receipt,
            tenant_id=generation.tenant,
            now_ms=now_ms,
            max_age_ms=receipt_max_age_ms() if max_age_ms is None else max_age_ms,
        )
        with self._cache_lock:
            self._published = candidate
        return candidate

    async def fetch_receipt(self) -> ReconciliationReceipt | None:
        """The engine's reconciliation receipt for this tenant (ARBORA-FLEET-R051.2.2)."""
        return await self._port.reconciliation_receipt()

    async def publish_from_engine(self, candidate: FleetCatalog) -> FleetCatalog:
        """Fetch the engine receipt and swap ``candidate`` in through the guard.

        The time is read after the fetch: the engine can issue its receipt while the
        request is on its way, and a receipt from the future is refused.
        """
        receipt = await self.fetch_receipt()
        return self.publish_generation(
            candidate, receipt, now_ms=int(time.time() * 1000)
        )

    async def generation_status(self) -> GenerationStatus:
        """Compare the active generation with the engine's current one.

        A replica behind the engine for longer than the convergence timeout is
        ``degraded`` with reason ``catalog_generation_behind``; it keeps serving
        its last-known-good catalog and never merges two generations.
        """
        context = await self._port.read_context()
        self._validate_context(context)
        page = await self._port.query_registered_servers(COMMONS_GRAPH, 1, None)
        self._verify_receipt(
            page.receipt, context, source=SERVER_QUERY_SOURCE, graph=COMMONS_GRAPH
        )
        if page.registry_revision < 0:
            raise FleetCatalogIntegrityError("engine generation is negative")
        active = self._published.generation if self._published else None
        behind = active is None or active.generation < page.registry_revision
        now = self._clock()
        if not behind:
            self._behind_since = None
            return GenerationStatus(
                self._replica,
                ReplicaState.CONVERGED,
                None,
                active,
                page.registry_revision,
            )
        if self._behind_since is None:
            self._behind_since = now
        lagging = now - self._behind_since > convergence_timeout_s()
        return GenerationStatus(
            self._replica,
            ReplicaState.DEGRADED if lagging else ReplicaState.CONVERGING,
            CATALOG_GENERATION_BEHIND if lagging else None,
            active,
            page.registry_revision,
        )

    async def read(
        self,
        *,
        kinds: Sequence[ComponentKind] = FLEET_COMPONENT_KINDS,
        fresh: bool = False,
    ) -> FleetCatalog:
        """Return a fully verified, deterministic live fleet snapshot.

        ``fresh`` gives a catalog whose read began after this call, so it holds a
        connector that no kept snapshot has (ARBORA-FLEET-R041.17.6). Other callers keep
        their snapshot until that read ends; then every older one is dropped, also when
        the read failed.
        """
        selected_kinds = self._validated_kinds(kinds)
        context = await (self._context_after_change() if fresh else self._context())
        return await self._snapshot((context, selected_kinds), fresh)

    async def _snapshot(self, key: _CopyKey, fresh: bool) -> FleetCatalog:
        if self._snapshot_ttl_s <= 0:
            return await self._read_full(*key)
        copy = self._copy(key)
        return await (copy.newer() if fresh else copy.take(self._snapshot_ttl_s))

    async def _context_after_change(self) -> ReadContext:
        """The context; without it nothing newer can be read, so no old one is served."""
        try:
            return await self._context()
        except Exception:
            self.forget()
            raise

    async def advance(self, *, again: bool = False, doubt: bool = False) -> bool:
        """Wait until one more read is over; whether it began after this call.

        See :meth:`CatalogCopy.advance` (ARBORA-FLEET-R067.3). With ``doubt`` it takes
        nothing from the kept list (ARBORA-FLEET-R067.4).
        """
        if self._snapshot_ttl_s <= 0:
            return True
        self._listing.doubted |= doubt
        return await (await self._fleet_copy()).advance(again=again)

    async def kept(self) -> FleetCatalog | None:
        """The snapshot at hand, however old; it waits for no read."""
        return (await self._fleet_copy()).kept

    async def _fleet_copy(self) -> CatalogCopy[FleetCatalog]:
        kinds = self._validated_kinds(FLEET_COMPONENT_KINDS)
        return self._copy((await self._context(), kinds))

    async def _context(self) -> ReadContext:
        context = await self._port.read_context()
        self._validate_context(context)
        return context

    def _copy(self, key: _CopyKey) -> CatalogCopy[FleetCatalog]:
        with self._cache_lock:
            if key not in self._copies and len(self._copies) >= _MAX_CACHED_SNAPSHOTS:
                busy = {k: copy for k, copy in self._copies.items() if not copy.idle}
                self._copies = busy
            read = partial(self._read_full, *key)
            return self._copies.setdefault(key, CatalogCopy(read, self._forget_others))

    def forget(self) -> None:
        """Drop every snapshot now: something that one of them shows was taken away."""
        self._forget_others(None)

    def _forget_others(self, renewed: CatalogCopy[FleetCatalog] | None) -> None:
        """Drop every snapshot but the one that was read just now, because of a change."""
        with self._cache_lock:
            others = [copy for copy in self._copies.values() if copy is not renewed]
        for copy in others:
            copy.forget()

    async def standing(self, server: str, part: tuple[str, str]) -> Any:
        """What the engine holds of one part now; nothing kept answers (R101.41)."""
        return await self._port.standing(server, part)

    async def save_bodies(self) -> None:
        """Keep the list and the bodies of the last whole catalog for the next start."""
        await self._bodies.save()
        await self._listing.save()

    async def _join_unmoved(
        self,
        context: ReadContext,
        kinds: tuple[ComponentKind, ...],
        registrations: Any,
        components: dict[str, ComponentRecord],
        skipped: list[SkippedComponent],
    ) -> FleetCatalog:
        """Join what was read; a body read from the engine must not have moved since."""
        at_hand = all(self._at_hand(context, item) for item in components.values())
        catalog = await self._join(context, registrations, components, skipped)
        if not at_hand:
            await self._require_unmoved(context, kinds, components)
        return catalog

    async def _read_full(
        self, context: ReadContext, kinds: tuple[ComponentKind, ...]
    ) -> FleetCatalog:
        registrations, revision = await self._read_servers(context)
        components, skipped = await self._read_components(context, kinds)
        await self._bodies.load()
        catalog = await self._join_unmoved(
            context, kinds, registrations, components, skipped
        )
        self._bodies.served(_bodies_of(catalog))
        return replace(
            catalog,
            generation=CatalogGeneration(
                tenant=context.tenant_id,
                generation=revision,
                digest=catalog_digest(components.values()),
            ),
        )

    @staticmethod
    def _validated_kinds(kinds: Sequence[ComponentKind]) -> tuple[ComponentKind, ...]:
        chosen = tuple(dict.fromkeys(kinds))
        if not chosen or "mcp_server" not in chosen:
            raise ValueError("fleet reads must include the mcp_server kind")
        if any(kind not in FLEET_COMPONENT_KINDS for kind in chosen):
            raise ValueError("fleet read contains an unsupported component kind")
        return chosen

    @staticmethod
    def _validate_context(context: ReadContext) -> None:
        claims = (
            context.tenant_id,
            context.principal_id,
            context.agent_id,
            context.audience,
            context.policy_version,
        )
        if any(not claim.strip() for claim in claims):
            raise FleetCatalogIntegrityError("verified read context is incomplete")

    @staticmethod
    def _verify_receipt(
        receipt: ReadReceipt,
        context: ReadContext,
        *,
        source: str,
        graph: str,
    ) -> None:
        if receipt != ReadReceipt(context=context, source=source, graph=graph):
            raise FleetCatalogIntegrityError(
                f"{source} response has mismatched context or provenance"
            )

    async def _read_servers(
        self, context: ReadContext
    ) -> tuple[dict[str, ServerRegistration], int]:
        servers: dict[str, ServerRegistration] = {}
        server_ids: set[str] = set()
        snapshot: tuple[int, int, str] | None = None
        async for page in self._server_pages():
            self._verify_receipt(
                page.receipt,
                context,
                source=SERVER_QUERY_SOURCE,
                graph=COMMONS_GRAPH,
            )
            identity = (
                page.total_live,
                page.registry_revision,
                page.registry_digest,
            )
            if snapshot is None:
                snapshot = identity
            elif identity != snapshot:
                raise FleetCatalogIntegrityError(
                    "registered-server snapshot changed during catalog read"
                )
            for server in page.entries:
                self._validate_server(server, observed_at_ms=page.observed_at_ms)
                if server.name in servers or server.server_id in server_ids:
                    raise FleetCatalogIntegrityError(
                        f"duplicate live server registration {server.name!r}"
                    )
                servers[server.name] = server
                server_ids.add(server.server_id)
        if snapshot is None or len(servers) != snapshot[0]:
            raise FleetCatalogIntegrityError(
                "registered-server pages did not exhaust the live snapshot"
            )
        return servers, snapshot[1]

    async def _read_components(
        self,
        context: ReadContext,
        kinds: tuple[ComponentKind, ...],
    ) -> tuple[dict[str, ComponentRecord], list[SkippedComponent]]:
        components: dict[str, ComponentRecord] = {}
        skipped: list[SkippedComponent] = []
        async for page in self._listed(context, kinds):
            self._verify_receipt(
                page.receipt,
                context,
                source=COMPONENT_SEARCH_SOURCE,
                graph=context.tenant_id,
            )
            skipped.extend(page.skipped)
            for entry in self._valid(page.entries, context, kinds, skipped):
                if entry.component_id in components:
                    raise FleetCatalogIntegrityError(
                        f"duplicate component {entry.component_id!r}"
                    )
                components[entry.component_id] = entry
        return components, skipped

    def _valid(
        self,
        entries: Iterable[ComponentRecord],
        context: ReadContext,
        kinds: tuple[ComponentKind, ...],
        skipped: list[SkippedComponent],
    ) -> Iterator[ComponentRecord]:
        """The entries that can be served; the others are named in ``skipped``."""
        for entry in entries:
            try:
                self._validate_component(entry, context, kinds)
            except FaultyRecord as fault:
                skipped.append(_skipped(entry, fault.reason))
            else:
                yield entry

    async def _require_unmoved(
        self,
        context: ReadContext,
        kinds: tuple[ComponentKind, ...],
        components: Mapping[str, ComponentRecord],
    ) -> None:
        """Refuse a catalog of which a component moved while its contents were read.

        A read that needs no content from the engine is the listing itself, so it needs
        no second one.

        The search lists current components only, so listing them again proves every one
        of them, after its content was read. One that came meanwhile is left for the
        next read.
        """
        now, _skipped_now = await self._read_components(context, kinds)
        for component_id, entry in components.items():
            if now.get(component_id) != entry:
                raise FleetCatalogIntegrityError(
                    f"component {component_id!r} changed during catalog read"
                )

    def _partition_components(
        self, components: dict[str, ComponentRecord], skipped: list[SkippedComponent]
    ) -> tuple[dict[str, ComponentRecord], dict[str, list[ComponentRecord]]]:
        servers = [c for c in components.values() if c.kind == "mcp_server"]
        server_components = self._sole_servers(servers, skipped)
        children: dict[str, list[ComponentRecord]] = {}
        for component in components.values():
            if component.kind == "mcp_server":
                continue
            fault = self._pin_fault(component, server_components)
            if fault:
                skipped.append(_skipped(component, fault))
                continue
            pin = cast(ComponentPin, component.provenance_server)
            children.setdefault(pin.component_id, []).append(component)
        return server_components, children

    @staticmethod
    def _sole_servers(
        servers: Sequence[ComponentRecord], skipped: list[SkippedComponent]
    ) -> dict[str, ComponentRecord]:
        """The server records by connector; two records of one connector are both out.

        A server record that was left out before claims its connector all the same.
        """
        claims = Counter(server.server_name for server in servers)
        claims.update(damaged_servers(skipped))
        sole: dict[str, ComponentRecord] = {}
        for server in servers:
            if claims[server.server_name] > 1:
                skipped.append(_skipped(server, "another record claims this connector"))
            else:
                sole[server.server_name] = server
        return sole

    def _pin_fault(
        self, component: ComponentRecord, servers: Mapping[str, ComponentRecord]
    ) -> str:
        """Why no server record serves ``component``, or ``""``."""
        pin = component.provenance_server
        parent = servers.get(component.server_name)
        if pin is None or parent is None or not self._pin_matches(pin, parent):
            return "unresolved server pin"
        return ""

    async def _join_server(
        self,
        context: ReadContext,
        registration: ServerRegistration | None,
        server_component: ComponentRecord,
        children: dict[str, list[ComponentRecord]],
        skipped: list[SkippedComponent],
    ) -> CatalogServer:
        server_content = await self._read_content(context, server_component)
        provided: list[CatalogComponent] = []
        ordered_children = sorted(
            children.get(server_component.component_id, []),
            key=lambda item: (item.kind, item.upstream_name, item.component_id),
        )
        for child in ordered_children:
            provided.extend(await self._provided(context, child, skipped))
        return CatalogServer(
            registration=registration,
            component=server_component,
            content=server_content,
            provides=tuple(provided),
        )

    async def _provided(
        self,
        context: ReadContext,
        child: ComponentRecord,
        skipped: list[SkippedComponent],
    ) -> tuple[CatalogComponent, ...]:
        try:
            content = await self._read_content(context, child)
        except FaultyRecord as fault:
            skipped.append(_skipped(child, fault.reason))
            return ()
        return (CatalogComponent(entry=child, content=content),)

    async def _joined(
        self,
        context: ReadContext,
        registration: ServerRegistration | None,
        server_component: ComponentRecord,
        children: dict[str, list[ComponentRecord]],
        skipped: list[SkippedComponent],
    ) -> tuple[CatalogServer, ...]:
        try:
            server = await self._join_server(
                context, registration, server_component, children, skipped
            )
        except FaultyRecord as fault:
            skipped.append(_skipped(server_component, fault.reason))
            return ()
        return (server,)

    async def _join(
        self,
        context: ReadContext,
        registrations: dict[str, ServerRegistration],
        components: dict[str, ComponentRecord],
        skipped: list[SkippedComponent],
    ) -> FleetCatalog:
        server_components, children = self._partition_components(components, skipped)
        known = damaged_servers(skipped).union(server_components)
        unadmitted = tuple(sorted(set(registrations).difference(known)))
        if unadmitted:
            # A registration precedes its catalog import, so this is a normal
            # onboarding state, not tampering. Skip the server; never fail boot.
            logger.warning(
                "fleet catalog skipped %d live server(s) without a current "
                "mcp_server component: %s",
                len(unadmitted),
                ", ".join(unadmitted),
            )
        joined: list[CatalogServer] = []
        for name, server_component in server_components.items():
            joined.extend(
                await self._joined(
                    context,
                    registrations.get(name),
                    server_component,
                    children,
                    skipped,
                )
            )
        _log_skipped(skipped)
        joined.sort(key=lambda item: item.component.server_name)
        return FleetCatalog(
            context=context,
            servers=tuple(joined),
            unadmitted=unadmitted,
            skipped=tuple(skipped),
        )

    async def _read_content(
        self, context: ReadContext, entry: ComponentRecord
    ) -> ComponentContent:
        key = self._content_key(context, entry)
        if self._snapshot_ttl_s > 0:
            with self._cache_lock:
                hit = self._contents.get(key)
            if hit is not None:
                return hit
        content = await self._content_of(context, entry)
        self._verify_receipt(
            content.receipt,
            context,
            source=COMPONENT_CONTENT_SOURCE,
            graph=context.tenant_id,
        )
        identity = (
            content.component_id == entry.component_id
            and content.entry_revision == entry.entry_revision
            and content.definition_digest == entry.definition_digest
            and content.content_digest == entry.content_digest
        )
        if not identity:
            raise FaultyRecord("its content does not match its current revision")
        if self._snapshot_ttl_s > 0:
            with self._cache_lock:
                if len(self._contents) >= _MAX_CACHED_CONTENTS:
                    self._contents.clear()
                self._contents[key] = content
        return content

    @staticmethod
    def _content_key(context: ReadContext, entry: ComponentRecord) -> tuple[Any, ...]:
        return (
            context,
            entry.component_id,
            entry.entry_revision,
            entry.definition_digest,
            entry.content_digest,
        )

    def _at_hand(self, context: ReadContext, entry: ComponentRecord) -> bool:
        """Whether this process has the content, which its revision never changes."""
        with self._cache_lock:
            if self._content_key(context, entry) in self._contents:
                return True
        return self._bodies.get(entry.content_digest) is not None

    async def _content_of(
        self, context: ReadContext, entry: ComponentRecord
    ) -> ComponentContent:
        """The content that is at hand, else what the engine answers."""
        return self._known_content(
            context, entry
        ) or await self._port.component_content(
            tenant_id=context.tenant_id,
            component_id=entry.component_id,
            entry_revision=entry.entry_revision,
        )

    def _known_content(
        self, context: ReadContext, entry: ComponentRecord
    ) -> ComponentContent | None:
        """The content whose bytes this process has: the engine's digest names them."""
        body = self._bodies.get(entry.content_digest)
        if body is None:
            return None
        return ComponentContent(
            component_id=entry.component_id,
            entry_revision=entry.entry_revision,
            definition_digest=entry.definition_digest,
            content_digest=entry.content_digest,
            media_type=entry.media_type,
            body=body,
            receipt=ReadReceipt(
                context=context,
                source=COMPONENT_CONTENT_SOURCE,
                graph=context.tenant_id,
            ),
        )

    async def _server_pages(self) -> AsyncIterator[ServerPage]:
        cursor: Any | None = None
        seen: set[str] = set()
        for _ in range(self._max_pages):
            page = await self._port.query_registered_servers(
                COMMONS_GRAPH, self._page_size, cursor
            )
            if (
                len(page.entries) > self._page_size
                or page.observed_at_ms <= 0
                or page.total_live < 0
                or page.registry_revision < 0
                or not self._is_digest(page.registry_digest)
            ):
                raise FleetCatalogIntegrityError("server query violated its page bound")
            yield page
            cursor = self._next_cursor(page.next_cursor, seen)
            if cursor is None:
                return
        raise FleetCatalogIntegrityError("server query exceeded its page bound")

    async def _listed(
        self, context: ReadContext, kinds: tuple[ComponentKind, ...]
    ) -> AsyncIterator[ComponentPage]:
        """Every component: what is kept and confirmed, and the engine's pages."""
        read = partial(self._component_pages, context, kinds)
        if set(kinds) != set(FLEET_COMPONENT_KINDS):
            async for page in read(None):
                yield page
            return
        receipt = ReadReceipt(
            context=context, source=COMPONENT_SEARCH_SOURCE, graph=context.tenant_id
        )
        async for found in self._listing.entries(read):
            if isinstance(found, ComponentPage):
                yield found
            else:
                yield ComponentPage(found, None, receipt)

    async def _component_pages(
        self,
        context: ReadContext,
        kinds: tuple[ComponentKind, ...],
        server_name: str | None = None,
    ) -> AsyncIterator[ComponentPage]:
        cursor: Any | None = None
        seen: set[str] = set()
        for _ in range(self._max_pages):
            page = await self._port.search_components(
                ComponentSearchRequest(
                    tenant_id=context.tenant_id,
                    kinds=kinds,
                    limit=self._page_size,
                    cursor=cursor,
                    server_name=server_name,
                )
            )
            if len(page.entries) > self._page_size:
                raise FleetCatalogIntegrityError(
                    "component search violated its page bound"
                )
            yield page
            cursor = self._next_cursor(page.next_cursor, seen)
            if cursor is None:
                return
        raise FleetCatalogIntegrityError("component search exceeded its page bound")

    @staticmethod
    def _next_cursor(cursor: Any | None, seen: set[str]) -> Any | None:
        if cursor is None:
            return None
        if isinstance(cursor, str):
            key = cursor
        else:
            dump = getattr(cursor, "model_dump_json", None)
            if not callable(dump):
                raise FleetCatalogIntegrityError("page cursor is not contract-typed")
            key = dump()
        if not key or len(key.encode("utf-8")) > 4096 or key in seen:
            raise FleetCatalogIntegrityError(
                "page cursor is empty, oversized, or cyclic"
            )
        seen.add(key)
        return cursor

    @staticmethod
    def _validate_server(server: ServerRegistration, *, observed_at_ms: int) -> None:
        malformed = (
            not server.server_id.startswith("srv:")
            or server.server_id != f"srv:{server.name}"
            or not server.name
            or not server.url
            or server.registered_at_ms <= 0
            or server.last_heartbeat_ms < server.registered_at_ms
            or server.lease_expires_at_ms <= server.last_heartbeat_ms
            or server.lease_expires_at_ms <= observed_at_ms
        )
        if malformed:
            raise FleetCatalogIntegrityError("malformed live server registration")

    @staticmethod
    def _validate_component(
        entry: ComponentRecord,
        context: ReadContext,
        kinds: tuple[ComponentKind, ...],
    ) -> None:
        _require_tenant(entry, context)
        valid = all(
            (
                entry.kind in kinds,
                entry.lifecycle == ComponentLifecycle.PUBLISHED,
                entry.entry_revision >= 1,
                bool(entry.component_id),
                bool(entry.server_name),
                FleetCatalogReader._is_digest(entry.definition_digest),
                FleetCatalogReader._is_digest(entry.content_digest),
            )
        )
        if not valid:
            raise FaultyRecord("malformed, unpublished or of another kind")
        if entry.kind == "mcp_server":
            if entry.provenance_server is not None:
                raise FaultyRecord("a server record can not name a server")
        elif entry.provenance_server is None:
            raise FaultyRecord("it names no server record")

    @staticmethod
    def _pin_matches(pin: ComponentPin, entry: ComponentRecord) -> bool:
        return (
            pin.component_id == entry.component_id
            and pin.kind == "mcp_server"
            and entry.kind == "mcp_server"
            and pin.definition_digest == entry.definition_digest
        )

    @staticmethod
    def _is_digest(value: str) -> bool:
        prefix = "sha256:"
        if len(value) != len(prefix) + 64 or not value.startswith(prefix):
            return False
        digest = value[len(prefix) :]
        return all(character in "0123456789abcdef" for character in digest)


class DeferredFleetCatalogReader:
    """One startup-only binding cell for the process fleet authority.

    The MCP surface is constructed before the engine transport exists. Passing
    this reader into ``MCPMultiplexer`` disables its static-file path from the
    first instruction; startup later installs exactly one Medulla-backed reader and
    performs the initial refresh before readiness. Calls before installation
    fail closed rather than discovering another catalog.
    """

    def __init__(self) -> None:
        self._reader: FleetCatalogReader | None = None

    @property
    def installed(self) -> bool:
        return self._reader is not None

    @property
    def reader(self) -> FleetCatalogReader | None:
        """The installed reader, or ``None`` until the authority installs."""
        return self._reader

    def install(self, reader: FleetCatalogReader) -> None:
        if self._reader is not None:
            raise RuntimeError("fleet catalog authority is already installed")
        self._reader = reader

    async def read(
        self,
        *,
        kinds: Sequence[ComponentKind] = FLEET_COMPONENT_KINDS,
        fresh: bool = False,
    ) -> FleetCatalog:
        if self._reader is None:
            # The typed, retryable refusal while the catalog warms (R078).
            from arbora.api.invoke.pipeline import OperationRefused
            from arbora.api.mcp.discovery import FLEET_RETRY_AFTER_S

            raise OperationRefused(
                "UNAVAILABLE",
                {"reason": "catalog warming", "retry_after_s": FLEET_RETRY_AFTER_S},
            )
        return await self._reader.read(kinds=kinds, fresh=fresh)

    async def standing(self, server: str, part: tuple[str, str]) -> Any:
        if self._reader is None:
            raise RuntimeError("the engine's catalog is not bound yet")
        return await self._reader.standing(server, part)

    async def advance(self, *, again: bool = False, doubt: bool = False) -> bool:
        if self._reader is None:
            raise RuntimeError("the engine's catalog is not bound yet")
        return await self._reader.advance(again=again, doubt=doubt)

    async def kept(self) -> FleetCatalog | None:
        return None if self._reader is None else await self._reader.kept()

    def forget(self) -> None:
        if self._reader is not None:
            self._reader.forget()

    async def save_bodies(self) -> None:
        if self._reader is not None:
            await self._reader.save_bodies()

    async def publish_from_engine(self, candidate: FleetCatalog) -> FleetCatalog:
        if self._reader is None:
            raise RuntimeError("fleet catalog authority is not installed")
        return await self._reader.publish_from_engine(candidate)

    async def generation_status(self) -> GenerationStatus:
        if self._reader is None:
            from arbora.api.invoke.pipeline import OperationRefused
            from arbora.api.mcp.discovery import FLEET_RETRY_AFTER_S

            raise OperationRefused(
                "UNAVAILABLE",
                {"reason": "catalog warming", "retry_after_s": FLEET_RETRY_AFTER_S},
            )
        return await self._reader.generation_status()

    async def fetch_receipt(self) -> ReconciliationReceipt | None:
        """The engine's reconciliation receipt, or ``None`` until the authority installs."""
        if self._reader is None:
            return None
        return await self._reader.fetch_receipt()

    async def active_generation(self) -> CatalogGeneration | None:
        """The generation the published catalog was read at, or ``None`` while warming."""
        if self._reader is None:
            return None
        published = self._reader.published
        return None if published is None else published.generation
