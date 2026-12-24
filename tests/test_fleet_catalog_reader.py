"""Focused contract tests for the Medulla-native fleet catalog reader."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from typing import Any

import pytest

from arbora.api.domain.fleet.catalog_faults import SkippedComponent
from arbora.api.domain.fleet.catalog_reader import (
    COMMONS_GRAPH,
    COMPONENT_CONTENT_SOURCE,
    COMPONENT_SEARCH_SOURCE,
    FLEET_COMPONENT_KINDS,
    SERVER_QUERY_SOURCE,
    ComponentContent,
    ComponentLifecycle,
    ComponentPage,
    ComponentPin,
    ComponentRecord,
    ComponentSearchRequest,
    DeferredFleetCatalogReader,
    FleetCatalogIntegrityError,
    FleetCatalogReader,
    ReadContext,
    ReadReceipt,
    ServerPage,
    ServerRegistration,
)
from arbora.api.domain.fleet.mcp_resource_reconciliation import (
    MCP_RESOURCE_FAMILIES,
    ReconciliationReceipt,
)
from arbora.fleet.state import FleetState

CONTEXT = ReadContext(
    tenant_id="tenant-a",
    principal_id="principal-a",
    agent_id="agent-a",
    audience="arbora",
    policy_version="policy-v1",
)
OTHER_CONTEXT = replace(CONTEXT, tenant_id="tenant-b")
SERVER_DEFINITION_DIGEST = "sha256:" + "a" * 64
SERVER_CONTENT_DIGEST = "sha256:" + "b" * 64
TOOL_DEFINITION_DIGEST = "sha256:" + "c" * 64
TOOL_CONTENT_DIGEST = "sha256:" + "d" * 64


def receipt(source: str, graph: str, context: ReadContext = CONTEXT) -> ReadReceipt:
    return ReadReceipt(context=context, source=source, graph=graph)


def server_page(
    *entries: ServerRegistration,
    cursor: str | None = None,
    context: ReadContext = CONTEXT,
    total_live: int | None = None,
) -> ServerPage:
    return ServerPage(
        entries=tuple(entries),
        next_cursor=cursor,
        observed_at_ms=3_000,
        total_live=len(entries) if total_live is None else total_live,
        registry_revision=1,
        registry_digest="sha256:" + "9" * 64,
        receipt=receipt(SERVER_QUERY_SOURCE, COMMONS_GRAPH, context),
    )


def component_page(
    *entries: ComponentRecord,
    cursor: str | None = None,
    context: ReadContext = CONTEXT,
) -> ComponentPage:
    return ComponentPage(
        entries=tuple(entries),
        next_cursor=cursor,
        receipt=receipt(COMPONENT_SEARCH_SOURCE, context.tenant_id, context),
    )


SERVER = ServerRegistration(
    server_id="srv:search-mcp",
    name="search-mcp",
    url="mcp-ref://search-mcp",
    resources=(("transport", "streamable-http"),),
    registered_at_ms=1_000,
    last_heartbeat_ms=2_000,
    lease_expires_at_ms=302_000,
)
SERVER_COMPONENT = ComponentRecord(
    component_id="mcp:search/mcp_server/search-mcp",
    kind="mcp_server",
    server_name="search-mcp",
    upstream_name="search-mcp",
    summary="Search server",
    tenant_id="tenant-a",
    entry_revision=3,
    definition_digest=SERVER_DEFINITION_DIGEST,
    content_digest=SERVER_CONTENT_DIGEST,
    lifecycle=ComponentLifecycle("published"),
    provenance_server=None,
)
SERVER_PIN = ComponentPin(
    component_id=SERVER_COMPONENT.component_id,
    kind="mcp_server",
    definition_digest=SERVER_COMPONENT.definition_digest,
)
TOOL_COMPONENT = ComponentRecord(
    component_id="mcp:search/tool/search",
    kind="tool",
    server_name="search-mcp",
    upstream_name="search",
    summary="Search documents",
    tenant_id="tenant-a",
    entry_revision=7,
    definition_digest=TOOL_DEFINITION_DIGEST,
    content_digest=TOOL_CONTENT_DIGEST,
    lifecycle=ComponentLifecycle("published"),
    provenance_server=SERVER_PIN,
)


def content(entry: ComponentRecord) -> ComponentContent:
    return ComponentContent(
        component_id=entry.component_id,
        entry_revision=entry.entry_revision,
        definition_digest=entry.definition_digest,
        content_digest=entry.content_digest,
        media_type="application/json",
        body=(entry.upstream_name + "-body").encode(),
        receipt=receipt(COMPONENT_CONTENT_SOURCE, CONTEXT.tenant_id),
    )


class FakeFleetCatalogPort:
    """Deterministic fake of the pending generated EG adapter."""

    def __init__(
        self,
        *,
        server_pages: list[ServerPage] | None = None,
        component_pages: list[ComponentPage] | None = None,
    ) -> None:
        self.context = CONTEXT
        self.server_pages = list(server_pages or [server_page(SERVER)])
        self.component_pages = list(
            component_pages or [component_page(SERVER_COMPONENT, TOOL_COMPONENT)]
        )
        entries = [entry for page in self.component_pages for entry in page.entries]
        #: What a second listing answers, after the contents were read.
        self.current = {entry.component_id: entry for entry in entries}
        self.listings = self.page = 0
        self.contents = {entry.component_id: content(entry) for entry in entries}
        self.server_calls: list[tuple[str, int, str | None]] = []
        self.search_calls: list[ComponentSearchRequest] = []

    async def read_context(self) -> ReadContext:
        return self.context

    async def query_registered_servers(
        self, graph: str, limit: int, cursor: str | None, /
    ) -> ServerPage:
        self.server_calls.append((graph, limit, cursor))
        return self.server_pages.pop(0)

    async def search_components(self, request: ComponentSearchRequest) -> ComponentPage:
        self.search_calls.append(request)
        return self._next_page(request)

    def _next_page(self, request: ComponentSearchRequest) -> ComponentPage:
        if request.cursor is None:
            self.listings += 1
            self.page = 0
        page = self.component_pages[self.page]
        self.page += 1
        if self.listings == 1:
            return page
        entries = [self.current.get(e.component_id) for e in page.entries]
        return replace(page, entries=tuple(e for e in entries if e is not None))

    async def component_content(
        self, *, tenant_id: str, component_id: str, entry_revision: int
    ) -> ComponentContent:
        return self.contents[component_id]

    async def reconciliation_receipt(self) -> ReconciliationReceipt | None:
        return None

    async def standing(self, server: str, part: tuple[str, str], /) -> Any:
        raise AssertionError("the reader asks about no single part here")


def reconciled_reader(port: FakeFleetCatalogPort) -> FleetCatalogReader:
    """A reader whose engine receipt acknowledges the generation it just read."""
    reader = FleetCatalogReader(port)
    read = reader.read
    generations: list[Any] = []

    async def read_and_note(*, fresh: bool = False) -> Any:
        catalog = await read()
        generations.append(catalog.generation)
        return catalog

    async def engine_receipt() -> ReconciliationReceipt:
        generation = generations[-1]
        return ReconciliationReceipt(
            tenant_id=generation.tenant,
            catalog_generation=generation.generation,
            snapshot_digest=generation.digest,
            acknowledged_families=MCP_RESOURCE_FAMILIES,
            issued_at_ms=int(time.time() * 1000),
        )

    patched: Any = reader
    patched.read = read_and_note
    source: Any = port
    source.reconciliation_receipt = engine_receipt
    return reader


def test_reader_joins_liveness_current_records_and_content_with_bounded_pages() -> None:
    port = FakeFleetCatalogPort(
        server_pages=[
            server_page(cursor="server-2", total_live=1),
            server_page(SERVER, total_live=1),
        ],
        component_pages=[
            component_page(SERVER_COMPONENT, cursor="component-2"),
            component_page(TOOL_COMPONENT),
        ],
    )

    catalog = asyncio.run(FleetCatalogReader(port, page_size=2).read())

    assert catalog.context == CONTEXT
    assert len(catalog.servers) == 1
    joined = catalog.servers[0]
    assert joined.registration == SERVER
    assert joined.component == SERVER_COMPONENT
    assert [item.entry for item in joined.provides] == [TOOL_COMPONENT]
    assert joined.provides[0].content.body == b"search-body"
    assert port.server_calls == [
        (COMMONS_GRAPH, 2, None),
        (COMMONS_GRAPH, 2, "server-2"),
    ]
    assert (
        port.search_calls
        == [
            ComponentSearchRequest("tenant-a", FLEET_COMPONENT_KINDS, 2, None),
            ComponentSearchRequest("tenant-a", FLEET_COMPONENT_KINDS, 2, "component-2"),
        ]
        * 2
    )  # once before and once after the contents: nothing moved meanwhile


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_reader_fails_closed_on_cross_tenant_search_receipt() -> None:
    port = FakeFleetCatalogPort(
        component_pages=[
            component_page(SERVER_COMPONENT, TOOL_COMPONENT, context=OTHER_CONTEXT)
        ]
    )

    with pytest.raises(FleetCatalogIntegrityError, match="mismatched context"):
        asyncio.run(FleetCatalogReader(port).read())


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_reader_fails_closed_when_search_entry_is_no_longer_current() -> None:
    port = FakeFleetCatalogPort()
    port.current[TOOL_COMPONENT.component_id] = replace(
        TOOL_COMPONENT, entry_revision=8
    )

    with pytest.raises(FleetCatalogIntegrityError, match="changed during catalog read"):
        asyncio.run(FleetCatalogReader(port).read())


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_reader_leaves_out_and_names_a_tool_with_an_unresolved_server_pin(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad_tool = replace(
        TOOL_COMPONENT,
        provenance_server=replace(
            SERVER_PIN,
            definition_digest="sha256:" + "e" * 64,
        ),
    )
    port = FakeFleetCatalogPort(
        component_pages=[component_page(SERVER_COMPONENT, bad_tool)]
    )

    catalog = asyncio.run(FleetCatalogReader(port).read())

    assert [server.component for server in catalog.servers] == [SERVER_COMPONENT]
    assert catalog.servers[0].provides == ()
    assert catalog.skipped == (
        SkippedComponent(
            bad_tool.component_id,
            "tool",
            "search-mcp",
            "unresolved server pin",
            name=bad_tool.upstream_name,
        ),
    )
    assert bad_tool.component_id in caplog.text


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_reader_leaves_out_and_names_a_tool_with_other_content() -> None:
    port = FakeFleetCatalogPort()
    port.contents[TOOL_COMPONENT.component_id] = replace(
        content(TOOL_COMPONENT), content_digest="sha256:" + "f" * 64
    )

    catalog = asyncio.run(FleetCatalogReader(port).read())

    assert catalog.servers[0].provides == ()
    [skipped] = catalog.skipped
    assert skipped.component_id == TOOL_COMPONENT.component_id
    assert "does not match" in skipped.reason


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_a_faulty_server_record_stops_its_connector_and_names_it_only() -> None:
    """The other connector is served; this one is not taken for one without a record."""
    other = replace(
        SERVER_COMPONENT,
        component_id="mcp:mail/mcp_server/mail-mcp",
        server_name="mail-mcp",
        definition_digest="not-a-digest",
    )
    mail_tool = replace(
        TOOL_COMPONENT,
        component_id="mcp:mail/tool/send",
        server_name="mail-mcp",
        provenance_server=replace(SERVER_PIN, component_id=other.component_id),
    )
    port = FakeFleetCatalogPort(
        component_pages=[
            component_page(SERVER_COMPONENT, TOOL_COMPONENT, other, mail_tool)
        ]
    )

    catalog = asyncio.run(FleetCatalogReader(port).read())

    [served] = catalog.servers
    assert [item.entry for item in served.provides] == [TOOL_COMPONENT]
    assert {(row.component_id, row.kind, row.connector) for row in catalog.skipped} == {
        (other.component_id, "mcp_server", "mail-mcp"),
        (mail_tool.component_id, "tool", "mail-mcp"),
    }


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_two_server_records_of_one_connector_serve_neither() -> None:
    twin = replace(SERVER_COMPONENT, component_id="mcp:other/mcp_server/search-mcp")
    port = FakeFleetCatalogPort(
        component_pages=[component_page(SERVER_COMPONENT, TOOL_COMPONENT, twin)]
    )

    catalog = asyncio.run(FleetCatalogReader(port).read())

    assert catalog.servers == ()
    assert {row.component_id for row in catalog.skipped} == {
        SERVER_COMPONENT.component_id,
        TOOL_COMPONENT.component_id,
        twin.component_id,
    }


@pytest.mark.spec("ARBORA-FLEET-R051.3")
def test_a_damaged_server_record_claims_its_connector_all_the_same() -> None:
    """The adapter left the real record out; the second one does not take its place."""
    damaged = SkippedComponent(
        "mcp:search/mcp_server/real", "mcp_server", "search-mcp", "damaged"
    )
    foreign = SkippedComponent("note", "mcp_server", "", "no pack", foreign=True)
    for skipped, served in ((damaged, 0), (foreign, 1)):
        page = component_page(SERVER_COMPONENT, TOOL_COMPONENT)
        port = FakeFleetCatalogPort(component_pages=[replace(page, skipped=(skipped,))])
        catalog = asyncio.run(FleetCatalogReader(port).read())
        assert len(catalog.servers) == served
        assert catalog.unadmitted == ()  # it has a record, so it is not "without one"


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_a_record_of_another_tenant_stops_the_whole_read() -> None:
    foreign = replace(TOOL_COMPONENT, tenant_id="tenant-b")
    port = FakeFleetCatalogPort(
        component_pages=[component_page(SERVER_COMPONENT, foreign)]
    )

    with pytest.raises(FleetCatalogIntegrityError, match="another tenant"):
        asyncio.run(FleetCatalogReader(port).read())


@pytest.mark.spec("ARBORA-FLEET-R051.1")
def test_reader_rejects_cyclic_cursor_without_unbounded_io() -> None:
    port = FakeFleetCatalogPort(
        server_pages=[server_page(cursor="repeat"), server_page(cursor="repeat")]
    )

    with pytest.raises(FleetCatalogIntegrityError, match="cyclic"):
        asyncio.run(FleetCatalogReader(port).read())
    assert len(port.server_calls) == 2


def test_deferred_reader_has_no_static_or_uninstalled_fallback() -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    deferred = DeferredFleetCatalogReader()

    # Fails closed while the catalog warms, with the typed retryable refusal
    # (ARBORA-FLEET-R078), never a static fallback.
    with pytest.raises(OperationRefused) as warming:
        asyncio.run(deferred.read())
    assert warming.value.code == "UNAVAILABLE"

    reader = FleetCatalogReader(FakeFleetCatalogPort())
    deferred.install(reader)
    catalog = asyncio.run(deferred.read())
    assert catalog.context == CONTEXT

    with pytest.raises(RuntimeError, match="already installed"):
        deferred.install(reader)


def test_reader_skips_a_live_server_without_a_component(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bare = replace(SERVER, server_id="srv:bare-mcp", name="bare-mcp")
    port = FakeFleetCatalogPort(server_pages=[server_page(SERVER, bare)])

    with caplog.at_level("WARNING", logger="arbora.api.domain.fleet.catalog_reader"):
        catalog = asyncio.run(FleetCatalogReader(port).read())

    assert [server.registration for server in catalog.servers] == [SERVER]
    assert catalog.unadmitted == ("bare-mcp",)
    assert "bare-mcp" in caplog.text


def test_reader_with_only_bare_registrations_returns_an_empty_catalog() -> None:
    bare = replace(SERVER, server_id="srv:bare-mcp", name="bare-mcp")
    port = FakeFleetCatalogPort(
        server_pages=[server_page(bare)], component_pages=[component_page()]
    )

    catalog = asyncio.run(FleetCatalogReader(port).read())

    assert catalog.servers == () and catalog.unadmitted == ("bare-mcp",)


def test_multiplexer_status_reports_unadmitted_servers_and_onboarding() -> None:
    from arbora.fleet.multiplexer import MCPMultiplexer

    port = FakeFleetCatalogPort(
        server_pages=[
            server_page(SERVER, replace(SERVER, server_id="srv:b-mcp", name="b-mcp"))
        ]
    )
    mux = MCPMultiplexer(reconciled_reader(port), fleet=FleetState())
    assert mux.status_snapshot()["unadmitted_servers"] == []

    asyncio.run(mux.refresh_engine_catalog())
    mux._fleet_onboarding = {"renewed": [], "onboarded": [], "failed": {}}

    status = mux.status_snapshot()
    assert status["unadmitted_servers"] == ["b-mcp"]
    assert status["fleet_onboarding"] == mux._fleet_onboarding


def test_reader_reuses_a_verified_snapshot_within_its_ttl() -> None:
    """One governed fleet.call admits its item several times: one EG read serves them."""
    port = FakeFleetCatalogPort()
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)

    first = asyncio.run(reader.read())
    asked = len(port.server_calls), len(port.search_calls)
    second = asyncio.run(reader.read())

    assert second is first
    assert (len(port.server_calls), len(port.search_calls)) == asked


@pytest.mark.spec("ARBORA-FLEET-R041.17.6")
def test_a_refresh_after_an_import_reads_what_the_engine_holds_now() -> None:
    """No kept snapshot, and none of a read that began before, hides a new connector."""
    port = GatedPort(server_pages=[server_page(SERVER) for _ in range(3)])
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)

    async def run() -> None:
        before = asyncio.create_task(reader.read())
        await asyncio.sleep(0)
        fresh = asyncio.create_task(reader.read(fresh=True))
        await asyncio.sleep(0)
        port.gate.set()
        old, new = await asyncio.gather(before, fresh)
        assert old is not new
        assert await reader.read() is new
        assert await reader.read(fresh=True) is not new

    asyncio.run(run())


@pytest.mark.spec("ARBORA-FLEET-R041.17.6")
def test_a_kept_snapshot_serves_until_the_fresh_read_ends_and_no_longer() -> None:
    port = GatedPort(server_pages=[server_page(SERVER) for _ in range(4)])
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)

    async def run() -> None:
        port.gate.set()
        old = await reader.read()
        port.gate.clear()
        fresh = asyncio.create_task(reader.read(fresh=True))
        await asyncio.sleep(0)
        assert await reader.read() is old  # nobody waits for the fresh read
        port.gate.set()
        new = await fresh
        assert new is not old and await reader.read() is new

        async def refuse(*_args: object) -> ServerPage:
            raise ConnectionError("engine")

        port.query_registered_servers = refuse  # type: ignore[method-assign]
        for fresh_first in (True, False):  # the old snapshot does not outlive a failure
            with pytest.raises(ConnectionError):
                await reader.read(fresh=fresh_first)

    asyncio.run(run())


@pytest.mark.spec("ARBORA-FLEET-R041.17.6")
def test_what_was_taken_away_is_not_served_from_a_kept_snapshot() -> None:
    """Also when the fresh read fails before it reads, or meets a read under way."""
    port: Any = GatedPort(server_pages=[server_page(SERVER) for _ in range(6)])
    port.gate.set()
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)
    context = port.read_context

    async def refuse() -> Any:
        raise ConnectionError("engine")

    async def run() -> None:
        first = await reader.read()
        reader.forget()
        second = await reader.read()
        assert second is not first
        port.read_context = refuse
        with pytest.raises(ConnectionError):
            await reader.read(fresh=True)
        port.read_context = context
        third = await reader.read()
        assert third is not second
        both = await asyncio.gather(reader.read(fresh=True), reader.read())
        assert both[0] is not third and await reader.read() is both[0]

    asyncio.run(run())


class GatedPort(FakeFleetCatalogPort):
    """A port whose server read waits on a gate: a slow full fleet read."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.gate = asyncio.Event()

    async def query_registered_servers(
        self, graph: str, limit: int, cursor: str | None, /
    ) -> ServerPage:
        await self.gate.wait()
        return await super().query_registered_servers(graph, limit, cursor)


@pytest.mark.spec("ARBORA-FLEET-R067")
def test_a_caller_deadline_never_cancels_the_shared_snapshot_read() -> None:
    """A read longer than the caller's budget still lands in the cache."""
    port = GatedPort()
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)

    async def scenario() -> tuple[object, object]:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.read(), timeout=0.01)
        joined = asyncio.create_task(reader.read())
        await asyncio.sleep(0)
        port.gate.set()
        first = await joined
        return first, await reader.read()

    first, second = asyncio.run(scenario())
    assert second is first
    assert len(port.server_calls) == 1


@pytest.mark.spec("ARBORA-FLEET-R067")
def test_a_stale_snapshot_is_served_while_one_refresh_runs() -> None:
    port = GatedPort(
        server_pages=[server_page(SERVER), server_page(SERVER)],
        component_pages=[
            component_page(SERVER_COMPONENT, TOOL_COMPONENT),
            component_page(SERVER_COMPONENT, TOOL_COMPONENT),
        ],
    )
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)

    async def scenario() -> None:
        port.gate.set()
        first = await reader.read()
        (copy,) = reader._copies.values()
        assert copy._kept is not None
        copy._kept = (copy._kept[0] - 61.0, copy._kept[1])
        port.gate.clear()
        stale = await asyncio.wait_for(reader.read(), timeout=1.0)
        assert stale is first
        assert await asyncio.wait_for(reader.read(), timeout=1.0) is first
        port.gate.set()
        assert await reader.advance() is False  # the refresh that runs already
        fresh = await reader.read()
        assert fresh is not first

    asyncio.run(scenario())
    assert len(port.server_calls) == 2


def test_reader_without_a_ttl_reads_eg_every_time() -> None:
    port = FakeFleetCatalogPort(
        server_pages=[server_page(SERVER), server_page(SERVER)],
        component_pages=[
            component_page(SERVER_COMPONENT, TOOL_COMPONENT),
            component_page(SERVER_COMPONENT, TOOL_COMPONENT),
        ],
    )
    reader = FleetCatalogReader(port)

    asyncio.run(reader.read())
    asyncio.run(reader.read())

    assert len(port.server_calls) == 2


def test_reader_rejects_a_negative_ttl() -> None:
    with pytest.raises(ValueError, match="snapshot_ttl_s"):
        FleetCatalogReader(FakeFleetCatalogPort(), snapshot_ttl_s=-1)


@pytest.mark.spec("ARBORA-FLEET-R026.1")
def test_default_bound_reads_a_fleet_above_8192_components() -> None:
    pages = 100  # beyond the old 64-page default, within 256

    class ManyPages:
        def __init__(self) -> None:
            self.calls = 0

        async def search_components(
            self, request: ComponentSearchRequest
        ) -> ComponentPage:
            self.calls += 1
            assert request.limit == 256
            more = f"c{self.calls}" if self.calls < pages else None
            return component_page(cursor=more)

    port = ManyPages()
    reader = FleetCatalogReader(port)  # type: ignore[arg-type]

    async def drain() -> int:
        return len([page async for page in reader._component_pages(CONTEXT, ())])

    assert asyncio.run(drain()) == pages
