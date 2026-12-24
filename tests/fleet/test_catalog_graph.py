"""Onboarding writes the agent-library catalog into EG (ARBORA-FLEET-R041.17)."""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest
from medulla import EngineResponseError
from medulla.connector_pack import PackAnnotations

from arbora.fleet import catalog_graph, catalog_write
from arbora.fleet import onboarding_capture as _onboarding_capture
from arbora.fleet.catalog_composition import rejection_codes
from arbora.fleet.catalog_graph import (
    CAT,
    CP,
    KG,
    RDF_TYPE,
    asset_iri,
    catalog_gaps,
    catalog_triples,
    connector_iri,
    task_iri,
    to_ntriples,
)
from arbora.fleet.catalog_replay import CatalogDeltaReceipt
from arbora.fleet.catalog_write import CatalogLedger, CatalogWrite
from arbora.fleet.kept_refusals import KeptRefusals
from arbora.fleet.onboarding_steps import OnboardingStepRefused
from tests.engine_wire import applied

SAYS_NOTHING = PackAnnotations()


def _entry(
    kind: str, name: str, uri: str, body: Any, stated: PackAnnotations = SAYS_NOTHING
) -> SimpleNamespace:
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    return SimpleNamespace(
        kind=SimpleNamespace(value=kind),
        name=name,
        uri=uri,
        body=data,
        annotations=stated,
    )


DECLARATION = {
    "connector": "servicenow-mcp",
    "sources": [
        {
            "source_id": "incidents",
            "record_type": "Incident",
            "tools": ["servicenow_get_incidents"],
            "description": "ServiceNow incident records",
        }
    ],
    "schema_mappings": {"Incident": {"ontology_class": "Incident", "fields": {}}},
}


def _pack() -> SimpleNamespace:
    entries = [
        _entry(
            "tool",
            "servicenow_get_incidents",
            "tool://servicenow-mcp/servicenow_get_incidents",
            {"description": "List incidents"},
            PackAnnotations(read_only_hint=True, side_effects="network"),
        ),
        _entry(
            "prompt",
            "incident_responder",
            "prompt://servicenow-mcp/incident_responder",
            {
                "definition": {
                    "name": "incident_responder",
                    "description": "Triage ITSM incidents",
                    "_meta": {
                        "team.knuckles/prompt": {
                            "systemPromptFor": "Incident",
                            "useCase": "incident triage",
                        }
                    },
                }
            },
        ),
        _entry(
            "prompt",
            "create_branch_prompt",
            "prompt://servicenow-mcp/create_branch_prompt",
            {"definition": {"name": "create_branch_prompt"}},
        ),
        _entry(
            "skill",
            "servicenow-api-operations",
            "skill://servicenow-api-operations/SKILL.md",
            b"# skill",
        ),
        _entry("resource", "resources", "connector://resources", DECLARATION),
    ]
    return SimpleNamespace(archive=SimpleNamespace(entries=entries, data=b""))


@pytest.mark.spec("ARBORA-FLEET-R041.17")
def test_pack_becomes_typed_assets_candidates_and_lineage() -> None:
    triples = set(catalog_triples("servicenow-mcp", _pack()))
    conn = connector_iri("servicenow-mcp")
    tool = asset_iri("servicenow-mcp", "tool", "servicenow_get_incidents")
    prompt = asset_iri("servicenow-mcp", "prompt", "incident_responder")
    plain = asset_iri("servicenow-mcp", "prompt", "create_branch_prompt")
    resource = asset_iri("servicenow-mcp", "resource", "incidents")
    skill = asset_iri("servicenow-mcp", "skill", "servicenow-api-operations")
    assert (conn, RDF_TYPE, f"{CP}Connector") in triples
    assert (tool, RDF_TYPE, f"{CAT}ToolAsset") in triples
    assert (tool, f"{CAT}actionType", "http://schema.org/SearchAction") in triples
    assert (skill, RDF_TYPE, f"{CAT}SkillAsset") in triples
    for node in (tool, prompt, skill, resource):
        assert (node, f"{CP}ofConnector", conn) in triples
        assert any(s == node and p == f"{CP}digest" for s, p, _ in triples)
    # Candidacy comes from the declared meta only.
    assert (prompt, RDF_TYPE, f"{KG}PromptCandidate") in triples
    assert (prompt, f"{KG}systemPromptFor", task_iri("incident triage")) in triples
    assert (task_iri("Incident"), f"{CP}servesClass", f"{KG}Incident") in triples
    assert (task_iri("incident triage"), RDF_TYPE, f"{KG}Task") in triples
    assert (plain, RDF_TYPE, f"{KG}PromptCandidate") not in triples
    assert not any(s == plain and p == f"{KG}systemPromptFor" for s, p, _ in triples)
    # The data resource names its class and is downstream of the tool that reads it.
    assert (resource, RDF_TYPE, f"{CAT}DataResource") in triples
    assert (resource, f"{CP}servesClass", f"{KG}Incident") in triples
    assert (tool, f"{CAT}lineageTo", resource) in triples


@pytest.mark.spec("ARBORA-FLEET-R041.17")
def test_ntriples_escape_literals_and_dedupe() -> None:
    text = to_ntriples(
        [
            ("urn:a", "urn:p", ('say "hi"\n',)),
            ("urn:a", "urn:p", ('say "hi"\n',)),
            ("urn:a", "urn:q", "urn:b"),
        ]
    )
    assert text.splitlines() == [
        '<urn:a> <urn:p> "say \\"hi\\"\\n" .',
        "<urn:a> <urn:q> <urn:b> .",
    ]


def _plain(term: str) -> str:
    return json.loads(term) if term.startswith('"') else term[1:-1]


def _item_of(triples: Any, subjects: set[str]) -> dict[str, str]:
    """The catalog item that each node belongs to: itself, or what it assigns."""
    assigned = {s: o[1:-1] for s, p, o in triples if p.endswith("assignedTo")}
    owners = {s: item for s, item in assigned.items() if item in subjects}
    return {s: s for s in subjects} | owners


class _Graph:
    """An in-memory stand-in for the engine graph behind the change envelope
    and ``Sparql``, the two methods the catalog write uses."""

    LINE = re.compile(r'^<([^>]*)> <([^>]*)> (<[^>]*>|".*") \.$')

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.lines: set[str] = set()
        self.add_calls: list[int] = []
        self.removed: list[str] = []
        self.envelopes: list[dict[str, Any]] = []
        monkeypatch.setattr(
            "medulla.generated.transactions.send_apply_change_envelope_draft",
            self.commit,
        )
        monkeypatch.setattr("medulla.generated.reasoning.send_sparql", self.sparql)
        monkeypatch.setattr(
            "arbora.semantic_provisioning.bind_session_graph",
            lambda _graph: contextlib.nullcontext(),
        )

    async def add(self, _client: Any, params: dict[str, Any], _graph: str) -> None:
        lines = params["ntriples"].splitlines()
        self.add_calls.append(len(lines))
        self.lines |= set(lines)

    async def commit(
        self, client: Any, params: dict[str, Any], graph: str, *, idempotency_key: str
    ) -> Any:
        """One commit: nobody reads between its steps."""
        draft = params["draft"]
        assert idempotency_key == draft["envelope_id"]  # a repeat finds the first one
        self.envelopes.append(draft)
        for operation in draft["mutation"]["operations"]:
            method = operation["method"]
            if method["method"] == "AddTriples":
                await self.add(client, method["params"], graph)
                continue
            lines = set(method["params"]["ntriples"].splitlines())
            self.removed += sorted(lines)
            self.lines -= lines
        return SimpleNamespace(payload=applied(params))

    def triples(self) -> list[tuple[str, str, str]]:
        return [m.groups() for m in map(self.LINE.match, sorted(self.lines)) if m]  # type: ignore[misc]

    @staticmethod
    def _term(raw: str) -> dict[str, str]:
        if raw.startswith("<"):
            return {"kind": "iri", "value": raw[1:-1]}
        return {"kind": "literal", "value": raw[1:-1]}

    def _receipt_rows(self, tenant: str) -> list[list[dict[str, str]]]:
        by_node: dict[str, dict[str, str]] = {}
        for s, p, o in self.triples():
            by_node.setdefault(s, {})[p.rsplit("delta", 1)[-1]] = _plain(o)
        keys = ("Tenant", "Generation", "Sequence", "Item", "Op", "Digest", "Items")
        return [
            [{"kind": "literal", "value": n[k]} for k in keys]
            for n in by_node.values()
            if n.get("Tenant") == tenant
        ]

    def _node_rows(self, subjects: set[str]) -> list[list[dict[str, str]]]:
        triples = self.triples()
        item_of = _item_of(triples, subjects)
        return [
            [self._term(f"<{term}>") for term in (item_of[s], s, p)] + [self._term(o)]
            for s, p, o in triples
            if s in item_of
        ]

    async def sparql(self, _client: Any, params: dict[str, Any], _graph: str) -> Any:
        query = params["query"]
        if "CatalogDeltaReceipt" in query:
            tenant = re.search(r'\?tenant = "([^"]*)"', query).group(1)  # type: ignore[union-attr]
            return SimpleNamespace(payload={"rows": self._receipt_rows(tenant)})
        listed = query.split("{", 2)[2].split("}")[0]
        subjects = set(re.findall(r"<([^>]*)>", listed))
        return SimpleNamespace(payload={"rows": self._node_rows(subjects)})


def _fleet() -> SimpleNamespace:
    return SimpleNamespace(
        session=SimpleNamespace(
            graph="tenant__homelab", actor=SimpleNamespace(actor_id="svc:arbora")
        ),
        tenant_client=object(),
        surfaces={},
        refusals=KeptRefusals(),
        _tenant=lambda: "acme",
        catalog_ledger=lambda: CatalogLedger(object(), "tenant__homelab", "acme"),
    )


async def _catalog_pass(fleet: Any, connector: str, pack: Any) -> None:
    """The catalog step of a pass, for one connector; its refusal is raised."""
    from arbora.fleet.fleet_import import Prepared
    from arbora.fleet.onboarding import FleetOnboarding

    endpoint = _onboarding_capture.FleetEndpoint(name=connector, url="http://c/mcp")
    write = FleetOnboarding.catalog_of(fleet, Prepared(endpoint, pack))
    for refusal in (await FleetOnboarding.write_catalogs(fleet, [write])).values():
        raise refusal


def _rich_pack(
    *, owner: str | None, tools: tuple[str, ...] = ("get_incidents",)
) -> SimpleNamespace:
    declaration: dict[str, Any] = {
        "sources": [
            {
                "source_id": "incidents",
                "record_type": "Incident",
                "key_field": "number",
                "tools": [tools[0]],
            }
        ],
        "schema_mappings": {
            "Incident": {
                "ontology_class": "Incident",
                "fields": {"number": {"property": "urn:p#number"}, "note": {}},
            }
        },
    }
    if owner:
        declaration["owner"] = owner
    entries = [
        _entry("tool", name, f"tool://c/{name}", {"description": name})
        for name in tools
    ]
    entries.append(
        _entry("resource", "resources", "connector://resources", declaration)
    )
    return SimpleNamespace(archive=SimpleNamespace(entries=entries, data=b""))


async def _write(graph: _Graph, pack: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "arbora.semantic_provisioning.catalog_content_digest",
        lambda _pack: "e" * 64,
    )
    await _catalog_pass(_fleet(), "c", pack)


@pytest.mark.spec("ARBORA-FLEET-R041.17.2")
async def test_a_refused_catalog_write_fails_the_connector_with_its_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet import onboarding

    graph = _Graph(monkeypatch)
    fleet = _fleet()
    monkeypatch.setattr(
        "arbora.semantic_provisioning.catalog_content_digest",
        lambda _pack: "e" * 64,
    )
    await _catalog_pass(fleet, "servicenow-mcp", _pack())
    assert f"<{KG}systemPromptFor>" in "\n".join(graph.lines)
    assert fleet.surfaces["servicenow-mcp"]["catalog_triples"] > 10

    async def refused(*_args: Any, **_kwargs: Any) -> None:
        raise EngineResponseError("SHACL_VIOLATION", "a data resource serves no class")

    monkeypatch.setattr(
        "medulla.generated.transactions.send_apply_change_envelope_draft", refused
    )
    graph.lines.clear()  # the engine holds nothing: everything is written again
    with pytest.raises(OnboardingStepRefused) as refusal:
        await _catalog_pass(fleet, "servicenow-mcp", _pack())
    report = fleet.surfaces["servicenow-mcp"]
    assert "SHACL_VIOLATION" in report["catalog_error"]
    # The state, and the code that the status, the metric and the page read.
    assert onboarding.failure_state(report, refusal.value) == (
        "catalog_refused",
        "SHACL_VIOLATION",
    )
    failed = {"servicenow-mcp": onboarding._failure(refusal.value)}
    assert rejection_codes(failed) == {"servicenow-mcp": "SHACL_VIOLATION"}


@pytest.mark.spec("ARBORA-FLEET-R041.17.1")
async def test_onboarding_writes_owner_version_hops_and_schema_nodes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _Graph(monkeypatch)
    await _write(graph, _rich_pack(owner=None), monkeypatch)
    triples = set(graph.triples())
    tool = asset_iri("c", "tool", "get_incidents")
    field = asset_iri("c", "field", "incidents.number")
    resource = asset_iri("c", "resource", "incidents")

    def has(s: str, p: str, o: str) -> bool:
        return (s, p, o) in triples

    # No declared owner: the mark says so, and nobody is named as one.
    assert not any("StewardshipAssignment" in line for line in graph.lines)
    assert has(tool, f"{CAT}flag", '"owner_missing"')
    assert has(tool, f"{CP}packVersion", '"' + "e" * 64 + '"')
    # One lineage edge plus the direct edge per hop.
    assert has(
        f"urn:arbora:lineage:operation:{quote(tool, safe='')}:to:{quote(resource, safe='')}",
        f"{CAT}hop",
        '"operation"',
    )
    assert has(tool, f"{CAT}lineageTo", f"<{resource}>")
    # A lineage read that starts at the connector finds its tools by the direct edge.
    assert has(connector_iri("c"), f"{CAT}lineageTo", f"<{tool}>")
    assert not any("urn:arbora:lineage:connector:" in line for line in graph.lines)
    assert has(resource, f"{CAT}lineageTo", f"<{field}>")
    # Schema, key and field nodes; an unmapped field is flagged.
    assert has(asset_iri("c", "schema", "incidents"), RDF_TYPE, f"<{CAT}SchemaAsset>")
    assert has(asset_iri("c", "key", "incidents.number"), f"{CAT}keyKind", '"primary"')
    assert has(field, f"{CP}servesProperty", "<urn:p#number>")
    # The shape allows the bare flag; the onboarding result names the field.
    assert has(resource, f"{CAT}flag", '"field_unmapped"')
    assert catalog_gaps(_rich_pack(owner=None)) == {
        "unmapped_fields": {"incidents": ["note"]}
    }
    assert asset_iri("c", "field", "incidents.note") not in {s for s, _, _ in triples}


@pytest.mark.spec("ARBORA-FLEET-R041.17.1")
async def test_onboarding_writes_the_declared_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned = _Graph(monkeypatch)
    await _write(owned, _rich_pack(owner="team:itsm"), monkeypatch)
    assert has_flag(owned, "owner_missing") is False
    assert any("<urn:arbora:principal:team%3Aitsm>" in line for line in owned.lines)


def has_flag(graph: _Graph, flag: str) -> bool:
    return any(f'"{flag}"' in line for line in graph.lines)


OWN = "https://knuckles-team.github.io/ontology/connector/notes#"


def _own_class_pack() -> SimpleNamespace:
    """A connector that declares its own class, and one source without a single class."""
    pack = _pack()
    declaration = {
        "sources": [
            {"source_id": "notes", "record_type": "note", "tools": []},
            {"source_id": "changes", "record_type": "raw_change_row", "tools": []},
            {"source_id": "incidents", "record_type": "Incident", "tools": []},
        ],
        "schema_mappings": {
            "note": {"ontology_class": "Note", "fields": {"color": {}}}
        },
    }
    turtle = (
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        f"<{OWN}Note> a owl:Class .\n<{OWN}Incident_Note> a owl:Class .\n"
    )
    pack.archive.entries[-1:] = [
        _entry("resource", "resources", "connector://resources", declaration),
        _entry("ontology", "notes", "ontology://notes", turtle.encode()),
    ]
    return pack


@pytest.mark.spec("ARBORA-FLEET-R041.17.3")
def test_a_resource_serves_the_class_its_own_ontology_declares() -> None:
    pack = _own_class_pack()
    base = catalog_triples("notes", pack)
    served = {s: o for s, p, o in base if p == f"{CP}servesClass" and ":resource:" in s}
    assert served == {
        asset_iri("notes", "resource", "notes"): f"{OWN}Note",
        asset_iri("notes", "resource", "incidents"): f"{KG}Incident",
    }


@pytest.mark.spec("ARBORA-FLEET-R041.17.3")
def test_the_catalog_says_of_an_own_class_that_it_is_a_class() -> None:
    """The tenant graph does not hold the ontology of a connector."""
    base = catalog_triples("notes", _own_class_pack())
    typed = {s for s, p, o in base if p == RDF_TYPE and o == catalog_graph.OWL_CLASS}
    assert typed == {f"{OWN}Note"}  # Incident is a class of the engine


CONNECTORS = "https://knuckles-team.github.io/ontology/connector/"


@pytest.mark.spec("ARBORA-FLEET-R041.17.3")
@pytest.mark.parametrize(
    ("iri", "own"),
    [
        (f"{CONNECTORS}notes-mcp#Note", True),
        (f"{CONNECTORS}notes#Note", True),
        (f"{CONNECTORS}paper-notes#Note", True),  # no connector has this name
        ("https://old.example.test/kg/notes#Note", True),
        ("https://old.example.test/kg/paper/Note", True),
        (f"{CONNECTORS}notes-mcp-two#Note", False),
        (f"{CONNECTORS}other#Note", False),
        (f"{CONNECTORS}other-mcp#Note", False),
        ("https://old.example.test/kg/other#Note", False),
        ("https://old.example.test/kg/Other/Note", False),
        (f"{KG}Note", False),
        (f"{CAT}Note", False),
        (f"{CONNECTORS}Paper#Note", False),  # no name that a connector can have
        ("urn:arbora:asset:other:tool:run", False),
    ],
)
def test_a_pack_declares_no_class_of_the_engine_or_of_another_connector(
    iri: str, own: bool
) -> None:
    others = frozenset({"other-mcp", "notes-mcp-two"})
    typed = catalog_graph._own_class("notes-mcp", iri, {"Note": iri}, others)
    assert typed == ([(iri, RDF_TYPE, catalog_graph.OWL_CLASS)] if own else [])
    assert catalog_graph._own_class("notes-mcp", iri, {}, others) == []


@pytest.mark.spec("ARBORA-FLEET-R041.17.3")
def test_a_source_without_a_class_is_no_data_resource_and_is_named() -> None:
    pack = _own_class_pack()
    base = catalog_triples("notes", pack)
    extra = catalog_graph.enrichment_triples("notes", pack, base, version="1")
    assert not any("changes" in str(term) for t in (*base, *extra) for term in t)
    assert catalog_gaps(pack) == {
        "unmapped_fields": {"notes": ["color"]},
        "sources_without_class": ["changes"],
    }


REAL_PACKS = Path(__file__).parents[1] / "fixtures" / "catalog_packs"


def _real_pack(connector: str) -> SimpleNamespace:
    """The declaration and the ontology that one published connector serves."""
    declaration = (REAL_PACKS / f"{connector}.resources.json").read_bytes()
    turtle = (REAL_PACKS / f"{connector}.ttl").read_bytes()
    entries = [
        _entry("resource", "resources", "connector://resources", declaration),
        _entry("ontology", connector, f"ontology://{connector}", turtle),
    ]
    return SimpleNamespace(archive=SimpleNamespace(entries=entries, data=b""))


def _served_classes(triples: Any) -> set[Any]:
    """The class of every data resource; each resource names exactly one."""
    nodes = {s for s, _p, o in triples if o == f"{CAT}DataResource"}
    served = [(s, o) for s, p, o in triples if p == f"{CP}servesClass" and s in nodes]
    assert sorted(s for s, _o in served) == sorted(nodes)
    return {o for _s, o in served}


@pytest.mark.parametrize(
    ("connector", "resources", "gap"),
    [
        ("nextcloud-agent", 7, "unmapped_fields"),
        ("dockerhub-api", 1, "unmapped_fields"),
        ("vaultwarden-mcp", 0, "sources_without_class"),
    ],
)
@pytest.mark.spec("ARBORA-FLEET-R041.17.3")
def test_the_catalog_of_a_published_connector_names_only_known_terms(
    connector: str, resources: int, gap: str
) -> None:
    pack = _real_pack(connector)
    base = catalog_triples(connector, pack)
    extra = catalog_graph.enrichment_triples(connector, pack, base, version="1")
    served = _served_classes(base)
    assert len(served) == resources
    # A class of the connector's own ontology is never written as a core class.
    own = catalog_graph.pack_classes(pack).values()
    assert served.isdisjoint(KG + iri.rsplit("#", 1)[-1] for iri in own)
    flags = {o for _, p, o in extra if p == f"{CAT}flag"}
    assert flags <= {("field_unmapped",), ("owner_missing",)}
    assert gap in catalog_gaps(pack)


@pytest.mark.spec("ARBORA-FLEET-R041.17.1")
async def test_departed_nodes_are_removed_and_batches_are_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _Graph(monkeypatch)
    monkeypatch.setattr(catalog_write, "batch_max_triples", lambda: 20)
    await _write(graph, _rich_pack(owner=None, tools=("a", "b")), monkeypatch)
    assert len(graph.add_calls) > 1 and max(graph.add_calls) <= 20
    # A first write is one commit that replaces nothing.
    assert (len(graph.envelopes), graph.removed) == (1, [])
    gone = asset_iri("c", "tool", "b")
    assert any(gone in line for line in graph.lines)
    await _write(graph, _rich_pack(owner=None, tools=("a",)), monkeypatch)
    assert not any(line.startswith(f"<{gone}>") for line in graph.lines)
    assert any(line.startswith(f"<{gone}>") for line in graph.removed)


@pytest.mark.spec("ARBORA-FLEET-R041.25")
@pytest.mark.parametrize("size", [20, 50_000])
async def test_a_renewed_item_changes_in_one_commit(
    monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    graph = _Graph(monkeypatch)
    monkeypatch.setattr(catalog_write, "batch_max_triples", lambda: size)
    await _write(graph, _rich_pack(owner="urn:team:one"), monkeypatch)
    tool = asset_iri("c", "tool", "get_incidents")
    # Another connector's node, and a link that the engine wrote about this one.
    foreign = {
        f'<{asset_iri("other", "tool", "x")}> <{CP}digest> "f" .',
        f"<{tool}> <{CAT}lineageTo> <{asset_iri('other', 'tool', 'x')}> .",
    }
    graph.lines |= foreign
    before = set(graph.lines)
    pack = _rich_pack(owner="urn:team:two")
    pack.archive.entries[0] = _entry(
        "tool", "get_incidents", "tool://c/get_incidents", {"description": "new text"}
    )

    async def refused(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(payload={"error": "conflict"})

    with monkeypatch.context() as patch:
        patch.setattr(
            "medulla.generated.transactions.send_apply_change_envelope_draft", refused
        )
        with pytest.raises(OnboardingStepRefused, match="not committed"):
            await _write(graph, pack, monkeypatch)
    assert graph.lines == before  # a refused change leaves the old values

    await _write(graph, pack, monkeypatch)
    assert len(graph.envelopes) == 2  # the first write and this change
    held: dict[tuple[str, str], list[str]] = {}
    for s, p, o in graph.triples():
        held.setdefault((s, p), []).append(o)
    assert len(held[tool, f"{CP}digest"]) == 1
    assert held[tool, "http://www.w3.org/2000/01/rdf-schema#comment"] == ['"new text"']
    owners = [o for (_s, p), o in held.items() if p == f"{CAT}principal"]
    assert owners and all(o == ["<urn:team:two>"] for o in owners)
    assert foreign <= graph.lines


@pytest.mark.spec("ARBORA-FLEET-R041.25")
async def test_a_forged_receipt_or_link_removes_no_foreign_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whoever may write triples can write a receipt; arbora must not delete for them."""
    graph = _Graph(monkeypatch)
    await _write(graph, _rich_pack(owner=None, tools=("a", "b")), monkeypatch)
    victim, gone = asset_iri("other", "tool", "x"), asset_iri("c", "tool", "b")
    plan = "urn:acme:plan"
    foreign = {
        f'<{victim}> <{CP}digest> "f" .',
        f'<{plan}> <{CAT}title> "secret" .',
        f"<{plan}> <{CAT}assignedTo> <{gone}> .",  # looks like an attachment
    }
    graph.lines |= foreign
    for sequence, node in enumerate((connector_iri("c"), "urn:acme:nobody"), 2):
        named = ((victim, "0"), (plan, "0"), (gone, "0"), ("urn:x> <urn:y", "0"))
        forged = CatalogDeltaReceipt("acme", 1, sequence, node, "upsert", named)
        graph.lines |= set(to_ntriples(forged.triples()).splitlines())
    await _write(graph, _rich_pack(owner=None, tools=("a",)), monkeypatch)
    assert foreign <= graph.lines
    assert not any(line.startswith(f"<{gone}>") for line in graph.lines)


@pytest.mark.spec("ARBORA-FLEET-R041.17.2")
@pytest.mark.parametrize("field", ["owner", "property", "ontology_class"])
def test_a_declaration_cannot_bring_a_triple_of_its_own(field: str) -> None:
    bad = "urn:a> <urn:b> <urn:c> .\n<urn:victim"
    pack = _rich_pack(owner=bad if field == "owner" else None)
    if field != "owner":
        entry = pack.archive.entries[-1]
        declared = json.loads(entry.body)
        mapping = declared["schema_mappings"]["Incident"]
        if field == "property":
            mapping["fields"]["number"]["property"] = bad
        else:
            mapping["ontology_class"] = bad
        entry.body = json.dumps(declared).encode()
    with pytest.raises(ValueError, match="not an IRI"):
        CatalogWrite.of("c", pack)


@pytest.mark.spec("ARBORA-FLEET-R022")
async def test_each_changed_connector_has_one_receipt_that_replays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet.catalog_replay import read_receipts, replay_deltas

    graph = _Graph(monkeypatch)
    await _write(graph, _rich_pack(owner=None), monkeypatch)
    await _write(graph, _rich_pack(owner=None), monkeypatch)  # no change, no receipt
    (first,) = await read_receipts(object(), "g", "acme")
    assert (first.sequence, first.op, first.item_id) == (
        1,
        "upsert",
        connector_iri("c"),
    )
    assert asset_iri("c", "tool", "get_incidents") in dict(first.items)
    await _write(graph, _rich_pack(owner=None, tools=("other",)), monkeypatch)
    later = await read_receipts(object(), "g", "acme")
    state: dict[str, dict[str, str]] = {}
    assert replay_deltas(later, state=state, applied=set()) == 2
    items = state[connector_iri("c")]
    assert asset_iri("c", "tool", "other") in items
    assert asset_iri("c", "tool", "get_incidents") not in items


@pytest.mark.spec("ARBORA-FLEET-R041.17")
def test_a_resource_serves_the_class_its_records_land_as_not_the_raw_record_type() -> (
    None
):
    """The engine refuses a served class neither the ontology nor the parent declares."""
    declaration = {
        "connector": "fixture-mcp",
        "sources": [{"source_id": "items", "record_type": "FixtureItem", "tools": []}],
        "schema_mappings": {
            "FixtureItem": {"ontology_class": "Document", "fields": {}}
        },
    }
    entries = [_entry("resource", "resources", "connector://resources", declaration)]
    pack = SimpleNamespace(archive=SimpleNamespace(entries=entries, data=b""))
    served = {
        o
        for _s, p, o in catalog_triples("fixture-mcp", pack)
        if p == f"{CP}servesClass"
    }
    assert served == {f"{KG}Document"}


@pytest.mark.spec("ARBORA-FLEET-R041.17")
def test_what_is_stored_of_an_item_is_asked_for_without_the_rest_of_the_graph() -> None:
    """The query runs on a standard engine: an item, its attachments and nothing else."""
    from pyoxigraph import Literal, NamedNode, Quad, QuerySolutions, Store

    from arbora.fleet.catalog_graph import CAT
    from arbora.fleet.catalog_write import _stored_query

    item, other, link, foreign = (
        NamedNode(f"https://example.org/{name}")
        for name in ("item", "other", "link", "foreign")
    )
    label = NamedNode("https://example.org/label")
    assigned = NamedNode(f"{CAT}assignedTo")
    store = Store()
    for node in (item, other, link, foreign):
        store.add(Quad(node, label, Literal(node.value)))
    store.add(Quad(link, assigned, item))
    store.add(Quad(foreign, assigned, other))
    rows = store.query(_stored_query([item.value]))
    assert isinstance(rows, QuerySolutions)
    found = sorted((row["s"].value, row["n"].value, row["p"].value) for row in rows)
    assert found == [
        (item.value, item.value, label.value),
        (item.value, link.value, label.value),
        (item.value, link.value, assigned.value),
    ]


@pytest.mark.spec("ARBORA-FLEET-R041.17")
@pytest.mark.parametrize(
    ("stated", "action"),
    [
        ({"read_only_hint": True, "side_effects": "network"}, "SearchAction"),
        ({"side_effects": "none"}, "SearchAction"),
        ({"read_only_hint": False, "side_effects": "external_write"}, "UpdateAction"),
        ({"destructive_hint": True}, "DeleteAction"),
        # Nothing said, or not enough.
        ({}, "UpdateAction"),
        ({"side_effects": "network"}, "UpdateAction"),
        # Contradictions: the stricter statement counts.
        ({"read_only_hint": True, "side_effects": "workspace_write"}, "UpdateAction"),
        ({"read_only_hint": False, "side_effects": "none"}, "UpdateAction"),
        ({"read_only_hint": True, "destructive_hint": True}, "DeleteAction"),
    ],
)
def test_the_kind_of_a_tool_comes_from_its_entry_in_the_index(
    stated: dict[str, Any], action: str
) -> None:
    # What the text of the tool claims about itself does not count.
    body = {"description": "x", "annotations": {"readOnlyHint": True}}
    entry = _entry("tool", "t", "tool://c/t", body, PackAnnotations(**stated))
    pack = SimpleNamespace(archive=SimpleNamespace(entries=[entry]))
    kinds = [o for _, p, o in catalog_triples("c", pack) if p == f"{CAT}actionType"]
    assert kinds == [f"http://schema.org/{action}"]
