"""The door lists and serves every admitted connector's items (ARBORA-FLEET-R102).

The catalog, the multiplexer operations and the fleet gateway are the real ones;
only the child connection is a double that records what was read, so the tests
prove the lists never fetch from a connector and a read goes through the relay.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet.catalog_items import CatalogItem, FleetCatalog
from arbora.fleet.gateway_ops import ConfirmingTools, FleetGateway
from arbora.fleet.multiplexer_ops import MultiplexerOps
from arbora.fleet.session_loads import SessionLoads
from arbora.mcp_server.door_content import ConnectorContentDoor
from arbora.security.operation_result import OpError, OpResult

SKILL_URI = "skill://deploy/SKILL.md"
ONTOLOGY_URI = "ontology://alpha/core.ttl"
TEMPLATE = "skill://deploy/{path*}"


def _item(kind: str, server: str, name: str, **details: Any) -> CatalogItem:
    return CatalogItem(
        f"fleet:{kind}:{server}/{name}",
        kind,  # type: ignore[arg-type]
        name,
        server=server,
        details=details or None,
    )


def _fleet() -> list[CatalogItem]:
    return [
        _item("tool", "alpha", "run"),
        _item(
            "prompt",
            "alpha",
            "auditor",
            title="Auditor",
            arguments=[{"name": "topic", "required": True}],
        ),
        _item("prompt", "alpha", "triage"),
        _item("skill", "alpha", "deploy"),
        _item("resource", "alpha", ONTOLOGY_URI),
        _item("resource_template", "alpha", TEMPLATE),
        _item("tool", "beta", "ping"),
        _item("prompt", "beta", "brief"),
        _item("resource", "beta", "manifest://beta"),
    ]


class _Mux:
    """The child connection: it records every read and answers none of a list."""

    def __init__(self) -> None:
        self.prompts: list[tuple[str, str, dict[str, str]]] = []
        self.reads: list[tuple[str, str]] = []

    async def get_server_prompt(
        self, *, server_name: str, name: str, arguments: dict[str, str], timeout: float
    ) -> dict[str, Any]:
        self.prompts.append((server_name, name, arguments))
        return {
            "name": name,
            "description": "rendered",
            "messages": [
                {
                    "role": "user",
                    "content": {"type": "text", "text": f"{server_name}:{name}"},
                    "text": f"{server_name}:{name}",
                }
            ],
        }

    async def read_server_resource(
        self, *, server_name: str, uri: str, timeout: float
    ) -> dict[str, str]:
        self.reads.append((server_name, uri))
        return {"uri": uri, "text": f"body of {uri}", "mimeType": "text/plain"}


class _Door:
    """One composed door: real catalog and relay, a request caller we can change."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.items: list[CatalogItem] = _fleet()
        self.hidden: set[str] = set()
        self.unadmitted: set[str] = set()
        self.caller: Any = self.make_caller()
        self.mux = _Mux()
        self.source_reads = 0

        async def source() -> tuple[CatalogItem, ...]:
            self.source_reads += 1
            return tuple(self.items)

        async def visible(item: CatalogItem, _caller: Any) -> bool:
            return item.server not in self.hidden

        async def idle(*_args: Any) -> Any:
            return None

        ops = MultiplexerOps(
            catalog=FleetCatalog([source], visible),
            sessions=SessionLoads(),
            loadable=visible,
            callable_item=visible,
            mount=idle,
            notify=idle,
            invoke=idle,
            health=lambda: {},
            unadmitted_servers=lambda: sorted(self.unadmitted),
        )
        self.gateway = FleetGateway(
            tool_for=idle,
            policy_check=idle,
            delegated_call=idle,
            catalog_ops=ops,
            surface_mux=self.mux,
            confirming_tools=ConfirmingTools(),
        )

        @contextlib.contextmanager
        def passthrough(_caller: Any) -> Iterator[None]:
            yield

        monkeypatch.setattr(
            "arbora.fleet.gateway_ops._verified_delegation", passthrough
        )
        self.projection = SimpleNamespace(
            caller_for_request=lambda: self.caller,
            invoke=self._invoke,
            services=None,
            registry=SimpleNamespace(digest="digest"),
        )
        self.binding = SimpleNamespace(projection=self.projection, ops=ops)
        self.door = ConnectorContentDoor(self.binding)

    @staticmethod
    def make_caller(*scopes: str) -> Any:
        scopes = scopes or ("mcp:discover", "mcp:delegate")
        actor = SimpleNamespace(authenticated=True, actor_id="p", tenant_id="t")
        return SimpleNamespace(
            authenticated=True,
            effective_scopes=frozenset(scopes),
            principal="p",
            tenant="t",
            session=SimpleNamespace(actor=actor),
            request_id="r",
            direct=True,
        )

    async def _invoke(
        self, op: str, params: dict[str, Any], caller: Any, *_a: Any, **_k: Any
    ) -> Any:
        method: Any = {
            "fleet.prompts.get": self.gateway.prompts_get,
            "fleet.resources.read": self.gateway.resources_read,
        }[op]
        try:
            return OpResult({"value": await method(caller, **params)})
        except OperationRefused as refused:
            return OpError(refused.code)

    def server(self, *, page: int | None = None) -> FastMCP:
        mcp = FastMCP("door", list_page_size=page)

        @mcp.prompt(name="native")
        def native() -> str:
            return "arbora's own prompt"

        @mcp.resource("arbora://native")
        def native_resource() -> str:
            return "arbora's own resource"

        mcp.add_middleware(self.door)
        return mcp


@pytest.fixture
def door(monkeypatch: pytest.MonkeyPatch) -> _Door:
    return _Door(monkeypatch)


@pytest.mark.spec("ARBORA-FLEET-R102")
async def test_standard_lists_include_admitted_connector_prompts_and_resources(
    door: _Door,
) -> None:
    async with Client(door.server()) as client:
        prompts = {p.name: p for p in await client.list_prompts()}
        resources = {str(r.uri): r for r in await client.list_resources()}
        templates = {t.uriTemplate for t in await client.list_resource_templates()}

        assert set(prompts) == {
            "native",
            "alpha/auditor",
            "alpha/triage",
            "beta/brief",
        }
        assert prompts["alpha/auditor"].title == "Auditor"
        assert [a.name for a in prompts["alpha/auditor"].arguments or ()] == ["topic"]
        assert set(resources) == {
            "arbora://native",
            SKILL_URI,
            ONTOLOGY_URI,
            "manifest://beta",
        }
        assert resources[ONTOLOGY_URI].name == f"alpha/{ONTOLOGY_URI}"
        assert templates == {TEMPLATE}
        # The lists read the snapshot: no connector was asked for anything.
        assert door.mux.prompts == [] and door.mux.reads == []

        # A connector's own agent prompt is read through the relay.
        rendered = await client.get_prompt("alpha/auditor", {"topic": "refs"})
        assert rendered.messages[0].content.text == "alpha:auditor"  # type: ignore[union-attr]
        assert door.mux.prompts == [("alpha", "auditor", {"topic": "refs"})]
        assert door.mux.prompts[0][0] == "alpha"

        for uri, server in (
            (ONTOLOGY_URI, "alpha"),
            (SKILL_URI, "alpha"),
            ("skill://deploy/references/guide.md", "alpha"),
            ("manifest://beta", "beta"),
        ):
            content = await client.read_resource(uri)
            assert content[0].text == f"body of {uri}"  # type: ignore[union-attr]
            assert door.mux.reads[-1] == (server, uri)
        # Arbora's own items still answer from arbora.
        assert (await client.read_resource("arbora://native"))[0].text.startswith(
            "arbora"
        )  # type: ignore[union-attr]
        assert (await client.get_prompt("native")).messages


@pytest.mark.spec("ARBORA-FLEET-R102")
async def test_a_hidden_connector_leaves_the_lists(door: _Door) -> None:
    door.hidden.add("beta")
    async with Client(door.server()) as client:
        names = {p.name for p in await client.list_prompts()}
        uris = {str(r.uri) for r in await client.list_resources()}
        assert names == {"native", "alpha/auditor", "alpha/triage"}
        assert "manifest://beta" not in uris
        # A hidden item and a missing one answer alike, and nothing is relayed.
        for hidden_read in (
            client.get_prompt("beta/brief"),
            client.get_prompt("beta/missing"),
            client.read_resource("manifest://beta"),
        ):
            with pytest.raises(Exception, match="(?i)not.found|unavailable|unknown"):
                await hidden_read
        assert door.mux.prompts == [] and door.mux.reads == []


@pytest.mark.spec("ARBORA-FLEET-R102")
async def test_a_caller_without_discovery_sees_only_arboras_own_items(
    door: _Door,
) -> None:
    door.caller = door.make_caller("mcp:delegate")
    async with Client(door.server()) as client:
        assert {p.name for p in await client.list_prompts()} == {"native"}
        assert {str(r.uri) for r in await client.list_resources()} == {
            "arbora://native"
        }
    door.caller = None
    async with Client(door.server()) as client:
        assert {p.name for p in await client.list_prompts()} == {"native"}


@pytest.mark.spec("ARBORA-FLEET-R102")
async def test_the_lists_are_paged(door: _Door) -> None:
    async with Client(door.server(page=2)) as client:
        first = await client.list_prompts_mcp()
        assert len(first.prompts) == 2 and first.nextCursor
        seen = [p.name for p in first.prompts]
        cursor = first.nextCursor
        while cursor:
            page = await client.list_prompts_mcp(cursor=cursor)
            assert len(page.prompts) <= 2
            seen.extend(p.name for p in page.prompts)
            cursor = page.nextCursor
        assert sorted(seen) == sorted(
            ["native", "alpha/auditor", "alpha/triage", "beta/brief"]
        )


class _Published:
    """The door's server side: counts the list-changed notices."""

    def __init__(self) -> None:
        self.prompts = 0
        self.resources = 0

    async def notify_prompts_changed(self) -> None:
        self.prompts += 1

    async def notify_resources_changed(self) -> None:
        self.resources += 1


@pytest.mark.spec("ARBORA-FLEET-R102")
async def test_admission_and_withdrawal_send_list_changed(door: _Door) -> None:
    published = _Published()
    await door.door.refresh_and_notify(published)  # the baseline
    before = (published.prompts, published.resources)

    assert await door.door.refresh_and_notify(published) is False
    assert (published.prompts, published.resources) == before

    door.items.append(_item("tool", "gamma", "go"))
    door.items.append(_item("prompt", "gamma", "plan"))
    assert await door.door.refresh_and_notify(published) is True
    assert (published.prompts, published.resources) == (before[0] + 1, before[1] + 1)
    async with Client(door.server()) as client:
        assert "gamma/plan" in {p.name for p in await client.list_prompts()}

    door.items[:] = [i for i in door.items if i.server != "gamma"]
    assert await door.door.refresh_and_notify(published) is True
    assert (published.prompts, published.resources) == (before[0] + 2, before[1] + 2)


@pytest.mark.spec("ARBORA-FLEET-R102")
async def test_a_configured_but_unadmitted_connector_is_not_listed(door: _Door) -> None:
    door.unadmitted.add("beta")
    published = _Published()
    assert door.unadmitted == {"beta"}
    signature = await door.door.admitted_signature()
    assert [name for name, _count in signature] == ["alpha"]
    await door.door.refresh_and_notify(published)


@pytest.mark.spec("ARBORA-FLEET-R102")
async def test_a_long_list_is_answered_whole_in_pages(door: _Door) -> None:
    """More than 1,000 items: none is left out, and the catalog is read once a page."""
    door.items = [_item("prompt", "alpha", f"p{n:04}") for n in range(2_300)]
    door.items.append(_item("resource", "omega", "data://last"))
    async with Client(door.server(page=500)) as client:
        first = await client.list_prompts_mcp()
        assert len(first.prompts) == 500 and first.next_cursor
        door.source_reads = 0
        listed = {prompt.name for prompt in await client.list_prompts()}
        assert door.source_reads == 5
        assert {f"alpha/p{n:04}" for n in range(2_300)} < listed
        read = await client.read_resource("data://last")
    assert read[0].text == "body of data://last"
