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

from arbora.fleet import catalog_graph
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


def _entry(kind: str, name: str, uri: str, body: Any) -> SimpleNamespace:
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    return SimpleNamespace(
        kind=SimpleNamespace(value=kind), name=name, uri=uri, body=data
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
            {"description": "List incidents", "annotations": {"readOnlyHint": True}},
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


class _Graph:
    """An in-memory stand-in for the engine graph behind ``AddTriples``,
    ``RemoveTriples`` and ``Sparql`` (the three methods the catalog write uses)."""

    LINE = re.compile(r'^<([^>]*)> <([^>]*)> (<[^>]*>|".*") \.$')

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.lines: set[str] = set()
        self.add_calls: list[int] = []
        self.removed: list[str] = []
        monkeypatch.setattr("medulla.generated.graph.send_add_triples", self.add)
        monkeypatch.setattr("medulla.generated.graph.send_remove_triples", self.remove)
        monkeypatch.setattr("medulla.generated.reasoning.send_sparql", self.sparql)
        monkeypatch.setattr(
            "arbora.semantic_provisioning.bind_session_graph",
            lambda _graph: contextlib.nullcontext(),
        )

    async def add(self, _client: Any, params: dict[str, Any], _graph: str) -> None:
        lines = params["ntriples"].splitlines()
        self.add_calls.append(len(lines))
        self.lines |= set(lines)

    async def remove(self, _client: Any, params: dict[str, Any], _graph: str) -> int:
        lines = set(params["ntriples"].splitlines())
        self.removed += sorted(lines)
        self.lines -= lines
        return len(lines)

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
            by_node.setdefault(s, {})[p.rsplit("delta", 1)[-1]] = o[1:-1]
        keys = ("Tenant", "Generation", "Sequence", "Item", "Op", "Digest")
        return [
            [self._term(f'"{n[k]}"') for k in keys]
            for n in by_node.values()
            if n.get("Tenant") == tenant
        ]

    def _node_rows(self, subjects: set[str]) -> list[list[dict[str, str]]]:
        triples = self.triples()
        owned = {
            s for s, p, o in triples if p.endswith("assignedTo") and o[1:-1] in subjects
        }
        return [
            [self._term(f"<{s}>"), self._term(f"<{p}>"), self._term(o)]
            for s, p, o in triples
            if s in subjects | owned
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
        _tenant=lambda: "acme",
    )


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
    from arbora.fleet import onboarding

    monkeypatch.setattr(
        "arbora.semantic_provisioning.catalog_content_digest",
        lambda _pack: "e" * 64,
    )
    endpoint = _onboarding_capture.FleetEndpoint(name="c", url="http://c/mcp")
    await onboarding.FleetOnboarding.write_catalog(_fleet(), endpoint, pack)  # type: ignore[arg-type]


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
    endpoint = _onboarding_capture.FleetEndpoint(
        name="servicenow-mcp", url="http://sn/mcp"
    )
    await onboarding.FleetOnboarding.write_catalog(fleet, endpoint, _pack())  # type: ignore[arg-type]
    assert f"<{KG}systemPromptFor>" in "\n".join(graph.lines)
    assert fleet.surfaces["servicenow-mcp"]["catalog_triples"] > 10

    class EngineRefusal(RuntimeError):
        code = "SHACL_VIOLATION"

    async def refused(*_args: Any, **_kwargs: Any) -> None:
        raise EngineRefusal("a data resource serves no class")

    monkeypatch.setattr(catalog_graph, "write_catalog", refused)
    with pytest.raises(onboarding.OnboardingStepRefused) as refusal:
        await onboarding.FleetOnboarding.write_catalog(fleet, endpoint, _pack())  # type: ignore[arg-type]
    report = fleet.surfaces["servicenow-mcp"]
    assert "SHACL_VIOLATION" in report["catalog_error"]
    # The state, and the code that the status, the metric and the page read.
    assert onboarding._failure_state(report, refusal.value) == (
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
    flat = {(s, p, o) for s, p, o in triples}

    def has(s: str, p: str, o: str) -> bool:
        return (s, p, o) in flat

    # Owner missing: the importing principal holds the assignment, flagged.
    steward = tool.replace("urn:arbora:asset:", "urn:arbora:steward:", 1)
    assert has(steward, f"{CAT}assignedTo", f"<{tool}>")
    assert has(steward, f"{CAT}principal", "<urn:arbora:principal:svc%3Aarbora>")
    assert has(tool, f"{CAT}flag", '"owner_missing"')
    assert has(tool, f"{CP}packVersion", '"' + "e" * 64 + '"')
    # One lineage edge plus the direct edge per hop.
    assert has(
        f"urn:arbora:lineage:operation:{quote(tool, safe='')}:to:{quote(resource, safe='')}",
        f"{CAT}hop",
        '"operation"',
    )
    assert has(tool, f"{CAT}lineageTo", f"<{resource}>")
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
    assert not any(s == asset_iri("c", "field", "incidents.note") for s, _, _ in flat)

    owned = _Graph(monkeypatch)
    await _write(owned, _rich_pack(owner="team:itsm"), monkeypatch)
    assert has_flag(owned, "owner_missing") is False
    assert any("<urn:arbora:principal:team%3Aitsm>" in line for line in owned.lines)


def has_flag(graph: _Graph, flag: str) -> bool:
    return any(f'"{flag}"' in line for line in graph.lines)


OWN = "https://example.test/ontology/connector/notes#"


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
def test_a_source_without_a_class_is_no_data_resource_and_is_named() -> None:
    pack = _own_class_pack()
    base = catalog_triples("notes", pack)
    extra = catalog_graph.enrichment_triples(
        "notes", pack, base, importer="svc", version="1"
    )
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
    extra = catalog_graph.enrichment_triples(
        connector, pack, base, importer="svc", version="1"
    )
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
    monkeypatch.setattr(catalog_graph, "batch_max_triples", lambda: 7)
    await _write(graph, _rich_pack(owner=None, tools=("a", "b")), monkeypatch)
    assert len(graph.add_calls) > 1 and max(graph.add_calls) <= 7
    gone = asset_iri("c", "tool", "b")
    assert any(gone in line for line in graph.lines)
    await _write(graph, _rich_pack(owner=None, tools=("a",)), monkeypatch)
    assert not any(line.startswith(f"<{gone}>") for line in graph.lines)
    assert any(line.startswith(f"<{gone}>") for line in graph.removed)


@pytest.mark.spec("ARBORA-FLEET-R022")
async def test_write_catalog_records_one_receipt_per_change_and_replays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet.catalog_replay import read_receipts, replay_deltas

    graph = _Graph(monkeypatch)
    await _write(graph, _rich_pack(owner=None), monkeypatch)
    receipts = await read_receipts(object(), "g", "acme")
    assert [r.sequence for r in receipts] == list(range(1, len(receipts) + 1))
    assert {r.op for r in receipts} == {"upsert"}
    first = len(receipts)
    await _write(graph, _rich_pack(owner=None), monkeypatch)
    assert (
        len(await read_receipts(object(), "g", "acme")) == first
    )  # no change, no receipt
    await _write(graph, _rich_pack(owner=None, tools=("other",)), monkeypatch)
    later = await read_receipts(object(), "g", "acme")
    assert any(r.op == "remove" for r in later)
    state: dict[str, str] = {}
    replay_deltas(later, state=state, applied=set())
    assert asset_iri("c", "tool", "other") in state
    assert asset_iri("c", "tool", "get_incidents") not in state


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
