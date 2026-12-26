"""Connector prompts, resources and skills through the one door (ARBORA-FLEET-R040)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet import onboarding_pass as _onboarding_pass
from arbora.fleet.admission import Facts
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.catalog_items import CatalogItem, FleetCatalog, items_of_server
from arbora.fleet.declarations import Declarations
from arbora.fleet.engine_standing import EngineStanding, Standing
from arbora.fleet.gateway_ops import ConfirmingTools, FleetGateway
from arbora.fleet.listed_servers import DIRECT_CALL_REQUIRED
from arbora.fleet.multiplexer_ops import MultiplexerOps
from arbora.fleet.onboarding import FleetOnboarding
from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.onboarding_pass import OnboardingReport, _onboard_all
from arbora.fleet.session_loads import SessionLoads
from arbora.fleet.surfaces import (
    NOT_SERVED,
    item_surface,
    pack_surface_counts,
    pack_surface_report,
    surface_report,
)

FULL = "full-mcp"
BARE = "bare-mcp"
SKILL_URI = "skill://deploy/SKILL.md"
ONTOLOGY_URI = "ontology://full/core.ttl"
SHAPES_URI = "shapes://full/core.shacl"


def _items() -> tuple[CatalogItem, ...]:
    return (
        CatalogItem(f"fleet:tool:{FULL}/run", "tool", "run", server=FULL),
        CatalogItem(f"fleet:prompt:{FULL}/triage", "prompt", "triage", server=FULL),
        CatalogItem(f"fleet:skill:{FULL}/deploy", "skill", "deploy", server=FULL),
        CatalogItem(
            f"fleet:resource:{FULL}/{ONTOLOGY_URI}",
            "resource",
            ONTOLOGY_URI,
            server=FULL,
        ),
        CatalogItem(
            f"fleet:resource:{FULL}/{SHAPES_URI}", "resource", SHAPES_URI, server=FULL
        ),
        CatalogItem(f"fleet:tool:{BARE}/ping", "tool", "ping", server=BARE),
    )


DECLARED = "connector://resources"


def _declaring(server: str, declaration: str | None) -> CatalogItem:
    ident = f"fleet:resource:{server}/{DECLARED}"
    return CatalogItem(
        ident, "resource", DECLARED, server=server, declaration=declaration
    )


class _Mux:
    """A fake multiplexer recording the governed child requests."""

    def __init__(self) -> None:
        self.prompts: list[tuple[str, str, dict[str, str]]] = []
        self.reads: list[tuple[str, str]] = []

    async def get_server_prompt(
        self, *, server_name: str, name: str, arguments: dict[str, str], timeout: float
    ) -> dict[str, Any]:
        self.prompts.append((server_name, name, arguments))
        return {"name": name, "description": "", "messages": []}

    async def read_server_resource(
        self, *, server_name: str, uri: str, timeout: float
    ) -> dict[str, str]:
        self.reads.append((server_name, uri))
        return {"uri": uri, "text": "body", "mimeType": "text/plain"}


def _caller(*scopes: str) -> Any:
    actor = SimpleNamespace(authenticated=True, actor_id="p", tenant_id="t")
    session = SimpleNamespace(actor=actor)
    return SimpleNamespace(
        effective_scopes=frozenset(scopes),
        principal="p",
        tenant="t",
        session=session,
        direct=True,
    )


def _gateway(
    *,
    hidden: frozenset[str] = frozenset(),
    level: str = "",
    more: tuple[CatalogItem, ...] = (),
) -> tuple[FleetGateway, _Mux]:
    async def source() -> tuple[CatalogItem, ...]:
        return _items() + more

    async def visible(item: CatalogItem, _caller: Any) -> bool:
        return item.id not in hidden

    async def mount(_item: Any, _forwarder: Any) -> None:
        return None

    async def notify(_session: str) -> bool:
        return True

    async def invoke(*_args: Any) -> None:
        return None

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], visible),
        sessions=SessionLoads(),
        loadable=visible,
        callable_item=visible,
        mount=mount,
        notify=notify,
        invoke=invoke,
        health=lambda: {},
    )
    mux = _Mux()

    async def unused(*_args: Any) -> Any:
        raise AssertionError("no tool call in a surface relay")

    gateway = FleetGateway(
        tool_for=unused,
        policy_check=unused,
        delegated_call=unused,
        catalog_ops=ops,
        surface_mux=mux,
        confirming_tools=ConfirmingTools(),
        asked_calls=AskedCalls(lambda _server: level, None),
    )
    return gateway, mux


def _patch_delegation(monkeypatch: pytest.MonkeyPatch) -> None:
    import contextlib

    @contextlib.contextmanager
    def passthrough(_caller: Any, **_: Any) -> Any:
        yield

    monkeypatch.setattr("arbora.fleet.gateway_ops._verified_delegation", passthrough)


# spec: ARBORA-FLEET-R040
def test_surface_classification_keeps_ontology_and_shapes_apart() -> None:
    assert item_surface("resource", ONTOLOGY_URI) == "ontology"
    assert item_surface("resource", SHAPES_URI) == "ontology"
    assert item_surface("resource", "manifest://full") == "resources"
    assert item_surface("skill", "deploy") == "skills"
    assert item_surface("mcp_prompt", "triage") == "prompts"
    assert item_surface("mcp_server", "x") is None


# spec: ARBORA-FLEET-R040
def test_report_says_not_served_instead_of_a_silent_zero() -> None:
    report = surface_report(
        {"tools": 2, "skills": 0, "prompts": 0, "resources": 1, "ontology": 0}
    )
    assert report["surfaces"]["tools"] == {"count": 2, "status": "served"}
    assert report["surfaces"]["prompts"] == {"count": 0, "status": NOT_SERVED}
    assert report["surface_gap"] == ["prompts", "skills", "ontology"]


# spec: ARBORA-FLEET-R040
def test_pack_counts_each_surface_and_reports_gaps() -> None:
    def entry(kind: str, uri: str) -> Any:
        return SimpleNamespace(kind=kind, uri=uri, name=uri)

    pack = SimpleNamespace(
        archive=SimpleNamespace(
            entries=(
                entry("tool", "tool://run"),
                entry("prompt", "prompt://triage"),
                entry("skill", SKILL_URI),
                entry("resource", ONTOLOGY_URI),
                entry("resource", "manifest://full"),
            )
        )
    )
    assert pack_surface_counts(pack) == {
        "tools": 1,
        "skills": 1,
        "prompts": 1,
        "resources": 1,
        "ontology": 1,
    }
    assert pack_surface_report(pack)["surface_gap"] == []
    bare = SimpleNamespace(
        archive=SimpleNamespace(entries=(entry("tool", "tool://ping"),))
    )
    assert pack_surface_report(bare)["surface_gap"] == [
        "prompts",
        "skills",
        "ontology",
    ]


# spec: ARBORA-FLEET-R040
@pytest.mark.asyncio
async def test_onboarding_record_carries_surfaces_for_changed_and_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def entry(kind: str, uri: str) -> Any:
        return SimpleNamespace(kind=kind, uri=uri, name=uri)

    async def capture(endpoint: FleetEndpoint, *, auth: Any = None) -> Any:
        return SimpleNamespace(
            archive=SimpleNamespace(
                server=None, entries=(entry("tool", "tool://ping"),)
            )
        )

    class Onboarding(FleetOnboarding):
        async def pack_unchanged(self, endpoint: Any, pack: Any) -> bool:
            return True

        async def renew_stale_receipt(self, pack: Any) -> bool:
            return False

        async def renew(self, *_args: Any, **_kw: Any) -> tuple[str, ...]:
            return ()

        def register_contracts(self, *_args: Any) -> None:
            return None

        async def published_components(self) -> dict[str, Any]:
            return {}

        async def describe(self, group: Any) -> dict[str, Exception]:
            return {}

    onboarding = Onboarding(
        engine=None,
        session=None,
        declarations=Declarations(),
        action_policies=ActionPolicies(),
        capture=capture,
    )
    report = OnboardingReport()
    monkeypatch.setattr(_onboarding_pass, "_child_auth", lambda *_: None)
    endpoint = FleetEndpoint(BARE, "http://bare/mcp")
    await _onboard_all(onboarding, [endpoint], report)
    assert report.renewed == [BARE]
    rendered = report.as_dict()["surfaces"][BARE]
    assert rendered["surface_gap"] == ["prompts", "skills", "ontology"]
    assert rendered["surfaces"]["tools"]["count"] == 1


# spec: ARBORA-FLEET-R040
@pytest.mark.asyncio
async def test_catalog_search_reports_surfaces_per_connector() -> None:
    gateway, _ = _gateway()
    caller = _caller("mcp:discover")
    result = await gateway.list(caller, servers=(FULL, BARE), kinds=("tool",))
    assert [item["name"] for item in result["items"]] == ["ping", "run"]
    full = result["servers"][FULL]
    assert full["surfaces"]["prompts"]["count"] == 1
    assert full["surfaces"]["ontology"]["count"] == 2
    assert full["surface_gap"] == []
    bare = result["servers"][BARE]
    assert bare["surfaces"]["prompts"]["status"] == NOT_SERVED
    assert bare["surface_gap"] == ["prompts", "skills", "ontology"]


# spec: ARBORA-FLEET-R040
@pytest.mark.asyncio
async def test_prompts_and_resources_list_keep_the_fleet_name() -> None:
    gateway, _ = _gateway()
    caller = _caller("mcp:discover")
    prompts = await gateway.prompts_list(caller)
    assert [(i["server"], i["name"]) for i in prompts["items"]] == [(FULL, "triage")]
    resources = await gateway.resources_list(caller)
    uris = {item["uri"] for item in resources["items"]}
    assert uris == {SKILL_URI, ONTOLOGY_URI, SHAPES_URI}
    assert {item["server"] for item in resources["items"]} == {FULL}


# spec: ARBORA-FLEET-R040
@pytest.mark.asyncio
async def test_prompt_get_and_resource_reads_relay_to_the_named_connector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_delegation(monkeypatch)
    gateway, mux = _gateway()
    caller = _caller("mcp:discover", "mcp:delegate")
    await gateway.prompts_get(caller, server=FULL, name="triage", arguments={"a": "b"})
    await gateway.resources_read(caller, server=FULL, uri=SKILL_URI)
    await gateway.resources_read(caller, server=FULL, uri=ONTOLOGY_URI)
    assert mux.prompts == [(FULL, "triage", {"a": "b"})]
    assert mux.reads == [(FULL, SKILL_URI), (FULL, ONTOLOGY_URI)]


# spec: ARBORA-FLEET-R040
# spec: ARBORA-FLEET-R040
@pytest.mark.asyncio
async def test_relay_refuses_unadmitted_hidden_and_unscoped_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_delegation(monkeypatch)
    gateway, mux = _gateway(hidden=frozenset({f"fleet:resource:{FULL}/{SHAPES_URI}"}))
    caller = _caller("mcp:discover", "mcp:delegate")
    for call in (
        gateway.resources_read(caller, server=FULL, uri=SHAPES_URI),
        gateway.resources_read(caller, server=FULL, uri="ontology://nope"),
        gateway.resources_read(caller, server=BARE, uri=ONTOLOGY_URI),
        gateway.prompts_get(caller, server=FULL, name="missing"),
    ):
        with pytest.raises(OperationRefused) as refused:
            await call
        assert refused.value.code == "NOT_FOUND"
    with pytest.raises(PermissionError, match="mcp:delegate"):
        await gateway.resources_read(
            _caller("mcp:discover"), server=FULL, uri=ONTOLOGY_URI
        )
    with pytest.raises(PermissionError, match="mcp:discover"):
        await gateway.prompts_list(_caller("mcp:delegate"))
    assert mux.reads == [] and mux.prompts == []


# spec: ARBORA-FLEET-R040
def test_relay_operations_are_registered_and_audited() -> None:
    from arbora.api.ops.fleet import operations
    from arbora.api.registry import AuditClass, Effect

    ops = {op.id: op for op in operations()}
    for op_id in (
        "fleet.prompts.list",
        "fleet.prompts.get",
        "fleet.resources.list",
        "fleet.resources.read",
    ):
        assert ops[op_id].effect is Effect.READ
    assert ops["fleet.prompts.get"].audit is AuditClass.EVENT
    assert ops["fleet.resources.read"].audit is AuditClass.EVENT
    assert ops["fleet.resources.read"].scopes == frozenset({"mcp:delegate"})


# spec: ARBORA-FLEET-R040
def test_a_schema_that_is_not_projected_shows_with_its_sizes() -> None:
    line = "ontology: 300000 bytes composed, bound 262144; the schema is not projected"
    archive = SimpleNamespace(entries=())
    pack = SimpleNamespace(archive=archive, unprojected_schemas=(line,))
    assert pack_surface_report(pack)["unprojected_schemas"] == [f"usable; {line}"]
    assert "unprojected_schemas" not in pack_surface_report(
        SimpleNamespace(archive=archive, unprojected_schemas=())
    )


ITEM_IDS = tuple(item.id for item in _items())


async def _refused(gateway: FleetGateway, caller: Any) -> list[tuple[str, Any]]:
    found = []
    for call in (
        gateway.prompts_get(caller, server=FULL, name="triage", arguments={"a": "b"}),
        gateway.resources_read(caller, server=FULL, uri=SKILL_URI),
    ):
        with pytest.raises(OperationRefused) as refused:
            await call
        found.append((refused.value.code, refused.value.details.get("reason")))
    return found


@pytest.mark.spec("ARBORA-FLEET-R040.5")
@pytest.mark.asyncio
async def test_content_of_a_server_with_secrets_goes_only_to_the_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_delegation(monkeypatch)
    gateway, mux = _gateway(level="all")
    person = _caller("mcp:discover", "mcp:delegate")
    inside = SimpleNamespace(**{**vars(person), "direct": False})
    refused = await _refused(gateway, inside)
    assert refused == [("POLICY_DENIED", DIRECT_CALL_REQUIRED)] * 2
    assert mux.prompts == [] and mux.reads == []
    await gateway.resources_read(person, server=FULL, uri=SKILL_URI)
    assert mux.reads == [(FULL, SKILL_URI)]


REVOKED = "the release of the connector does not fit"
REFUSED = Facts(release="RELEASE_DIGEST_MISMATCH")


def _taken_out(monkeypatch: pytest.MonkeyPatch, hidden: frozenset[str]) -> Any:
    _patch_delegation(monkeypatch)
    asked = frozenset({"files:read"})
    monkeypatch.setattr(
        "arbora.fleet.multiplexer_ops.asked_scopes", lambda _server: asked
    )

    async def held(_server: str, _part: Any) -> Standing:
        return Standing(None, None)

    async def nothing() -> bool:
        return False

    gateway, mux = _gateway(hidden=hidden)
    ops: Any = gateway._catalog_ops
    ops._standing = EngineStanding(held, nothing, known=lambda _server: REFUSED)
    return gateway, mux


@pytest.mark.spec("ARBORA-FLEET-R040.5")
@pytest.mark.asyncio
@pytest.mark.parametrize("hidden", [frozenset(), frozenset(ITEM_IDS)])
async def test_a_connector_that_is_taken_out_serves_no_content(
    monkeypatch: pytest.MonkeyPatch, hidden: frozenset[str]
) -> None:
    gateway, mux = _taken_out(monkeypatch, hidden)
    person = _caller("mcp:discover", "mcp:delegate", "files:read")
    assert await _refused(gateway, person) == [("UNAVAILABLE", REVOKED)] * 2
    assert mux.prompts == [] and mux.reads == []


@pytest.mark.spec("ARBORA-FLEET-R101.43")
@pytest.mark.asyncio
async def test_the_reason_stays_hidden_from_who_could_not_read_it_anyway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway, mux = _taken_out(monkeypatch, frozenset(ITEM_IDS))
    refused = await _refused(gateway, _caller("mcp:discover", "mcp:delegate"))
    assert refused == [("NOT_FOUND", "fleet item is unavailable")] * 2
    assert mux.prompts == [] and mux.reads == []


@pytest.mark.spec("ARBORA-FLEET-R101.41")
async def test_a_connector_switched_off_during_the_mount_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet.gateway_ops import require_admission

    _patch_delegation(monkeypatch)
    gateway, served = _gateway()
    mux: Any = served
    now = [Standing(None, None)]

    async def held(_server: str, _part: Any) -> Standing:
        return now[0]

    async def nothing() -> bool:
        return False

    ops: Any = gateway._catalog_ops
    ops._standing = EngineStanding(held, nothing)
    kept = mux.read_server_resource, mux.get_server_prompt

    def slow(read: Any) -> Any:
        async def mounted(**options: Any) -> Any:
            now[0] = Standing(None, None, recorded=Facts(switched_off=True))
            await require_admission(FULL)  # as the relay does before each read
            return await read(**options)

        return mounted

    slowed: Any = mux
    slowed.read_server_resource, slowed.get_server_prompt = map(slow, kept)
    person = _caller("mcp:discover", "mcp:delegate")
    for call in (
        lambda: gateway.resources_read(person, server=FULL, uri=SKILL_URI),
        lambda: gateway.prompts_get(
            person, server=FULL, name="triage", arguments={"a": "b"}
        ),
    ):
        now[0] = Standing(None, None)
        with pytest.raises(OperationRefused) as refused:
            await call()
        assert "switched the connector off" in str(refused.value.details["reason"])
    assert mux.prompts == [] and mux.reads == []


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_declarations_come_from_the_admitted_packs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_delegation(monkeypatch)
    more = (
        _declaring(FULL, "{}"),
        _declaring(BARE, None),
        _declaring("hidden-mcp", "{}"),
        replace(_declaring("scoped-mcp", "{}"), required_scopes=frozenset({"x:read"})),
    )
    hidden = frozenset({f"fleet:resource:hidden-mcp/{DECLARED}"})
    gateway, mux = _gateway(hidden=hidden, more=more)
    person = _caller("mcp:discover", "mcp:delegate")
    assert await gateway.declarations(person) == {FULL: "{}", BARE: None}
    assert mux.reads == []
    for one in ("mcp:discover", "mcp:delegate"):
        with pytest.raises(PermissionError):
            await gateway.declarations(_caller(one))


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_only_a_read_decides_about_a_server_with_secrets_or_taken_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_delegation(monkeypatch)
    person = _caller("mcp:discover", "mcp:delegate")
    more = (_declaring(FULL, "{}"),)
    secret, _ = _gateway(level="all", more=more)
    assert await secret.declarations(person) == {FULL: None}
    gone, _ = _gateway(more=more)
    ops: Any = gone._catalog_ops
    ops._standing._known = lambda _server: REFUSED
    assert await gone.declarations(person) == {FULL: None}


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
def test_the_state_of_a_connection_is_the_one_of_the_fleet_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_delegation(monkeypatch)
    gateway, _ = _gateway()
    ops: Any = gateway._catalog_ops
    ops._health = lambda: {FULL: {"state": "failed"}, BARE: {}}
    assert gateway.connection_states(_caller("mcp:discover")) == {FULL: "failed"}
    with pytest.raises(PermissionError, match="mcp:discover"):
        gateway.connection_states(_caller())


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
def test_an_item_keeps_the_declaration_and_no_other_body() -> None:
    def provided(name: str) -> Any:
        entry = SimpleNamespace(
            kind="mcp_resource", server_name=FULL, upstream_name=name, summary=""
        )
        return SimpleNamespace(entry=entry, content=SimpleNamespace(body=b"{}"))

    server = SimpleNamespace(
        component=SimpleNamespace(entry_revision=1),
        provides=(provided(DECLARED), provided("manifest://full")),
    )
    kept = {item.name: item.declaration for item in items_of_server(server)}
    assert kept == {DECLARED: "{}", "manifest://full": None}
    assert all("declaration" not in item.public() for item in items_of_server(server))
