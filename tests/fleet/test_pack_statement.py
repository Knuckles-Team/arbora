"""Onboarding states what a pack cannot know (ARBORA-FLEET-R041.17)."""

from __future__ import annotations

import contextlib
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet import onboarding
from arbora.fleet.catalog_composition import rejection_codes
from arbora.fleet.catalog_graph import catalog_gaps, to_ntriples
from arbora.fleet.fleet_import import Prepared
from arbora.fleet.listed_tools import report_of
from arbora.fleet.onboarding_steps import failure_state
from arbora.fleet.pack_statement import evidence_digest
from arbora.fleet.tool_rows import EngineToolRows, listed_digest
from tests.fleet.test_fleet_onboarding import (
    ALPHA,
    BETA,
    TENANT,
    _onboarding,
    _Registry,
    _run_in_session,
)

DIGEST = "7" * 64


def _pack(declaration: Any = None, turtle: bytes = b"") -> SimpleNamespace:
    bodies = [
        ("connector://resources", json.dumps(declaration or {}).encode()),
        ("ontology://notes", turtle),
    ]
    entries = [SimpleNamespace(uri=uri, body=body) for uri, body in bodies]
    return SimpleNamespace(archive=SimpleNamespace(entries=entries, data=b""))


def _receipt(name: str, version: str = "1.0.0", generation: int = 1) -> Any:
    return SimpleNamespace(
        definition_key=f"tool:{name}",
        new_version=version,
        old_schema_digest=None,
        new_schema_digest="a" * 64,
        decision_id=None,
        generation=generation,
    )


def _item(endpoint: Any, *, held: Any = None, sent: bool = True) -> Prepared:
    return Prepared(
        endpoint,
        _pack(),
        (_receipt("x"),),
        sent=sent,
        pack_digest=DIGEST,
        held=held,
    )


def _held(connector: str, **more: Any) -> SimpleNamespace:
    evidence = evidence_digest(TENANT, connector, "2.0.0", (_receipt("x"),))
    stored = {"catalog": "written", "evidence_digest": evidence, "failed_attempt": None}
    return SimpleNamespace(**stored | more)


class _Engine(_Registry):
    """Answers each statement; the connectors in ``codes`` are refused."""

    def __init__(self, **codes: str) -> None:
        super().__init__()
        self.codes = codes
        self.stated: list[dict[str, Any]] = []

    def _on_describe(self, params: Any, key: Any) -> Any:
        request = params["op"]["request"]
        assert request["context"]["idempotency_key"] == key
        self.stated.append(request)
        return {
            "schema_version": 1,
            "tenant_id": TENANT,
            "outcomes": [self._outcome(row) for row in request["statements"]],
        }

    def _outcome(self, row: dict[str, Any]) -> dict[str, Any]:
        name = row["connector"]
        code = self.codes.get(name.partition("-")[0])
        if code:
            return {
                "outcome": "refused",
                "connector": name,
                "code": code,
                "detail": "another head",
            }
        return {
            "outcome": "accepted",
            "connector": name,
            "pack_digest": row["pack_digest"],
            "agreement": "matches",
        }


def _describe(engine: _Engine, *group: Prepared) -> tuple[Any, dict[str, Exception]]:
    fleet = _onboarding(engine)
    release = {"version": "2.0.0", "verified": True}
    fleet.surfaces.update({item.name: {"release": release} for item in group})
    return fleet, _run_in_session(fleet.describe(list(group)))


@pytest.mark.spec("ARBORA-FLEET-R041.17")
def test_a_group_is_stated_in_one_request() -> None:
    engine = _Engine()
    _fleet, refused = _describe(engine, _item(ALPHA), _item(BETA))
    assert refused == {} and len(engine.stated) == 1
    rows = engine.stated[0]["statements"]
    assert [row["connector"] for row in rows] == [ALPHA.name, BETA.name]
    evidence = evidence_digest(TENANT, ALPHA.name, "2.0.0", (_receipt("x"),))
    receipt = rows[0].pop("receipt")
    assert receipt["evidence_digest"] == evidence and evidence in receipt["receipt_id"]
    assert receipt["admitted_at_ms"] > 0
    # Nobody is named as the owner of what a pack leaves without one.
    assert rows[0] == {
        "connector": ALPHA.name,
        "pack_digest": DIGEST,
        "server_version": "2.0.0",
        "differences": [],
    }


def _with_tools(*names: str) -> SimpleNamespace:
    entries = [
        SimpleNamespace(
            uri=f"tool://{name}",
            kind="tool",
            name=name,
            body=json.dumps({"description": f"About {name}."}).encode(),
        )
        for name in names
    ]
    return SimpleNamespace(archive=SimpleNamespace(entries=entries, data=b""))


def _listed(*names: str) -> dict[str, Any]:
    return {"tools": [{"name": n, "description": f"About {n}."} for n in names]}


@pytest.mark.spec("ARBORA-FLEET-R041.29")
@pytest.mark.parametrize("slim", [True, False])
def test_a_switched_off_tool_is_named(
    slim: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    probe = _listed("look", "extra")

    async def served(endpoint: Any, *, auth: Any, evidence: str) -> tuple[Any, ...]:
        asked.append(evidence)
        return (SimpleNamespace(name="look"), SimpleNamespace(name="extra"))

    monkeypatch.setattr(onboarding, "served_tools", served)
    if slim:
        reader = EngineToolRows(None, tenant_id=TENANT, scope=contextlib.nullcontext)
        probe = reader.resident(probe)
    fleet = _onboarding(_Engine())
    fleet = dataclasses.replace(fleet, listed_tools=lambda _name: listed_digest(probe))

    def compared(*stated: str) -> Any:
        pack = _with_tools(*stated)
        return _run_in_session(fleet._completed(ALPHA, pack, "", None, None))

    same = compared("extra", "look")
    assert same.differences == () and asked == []  # an equal list costs no request
    different = compared("look", "wipe")
    found = different.differences
    assert asked == [""], "nothing is proven about this server"
    assert different.added == ()
    assert found == (
        {"tool": "extra", "served": True},
        {"tool": "wipe", "served": False},
    )
    assert report_of(different) == {"differs_from_pack": ["extra", "wipe"]}
    engine = _Engine()
    item = _item(ALPHA, held=_held(ALPHA.name), sent=False)
    item.differences = found  # a changed switch is stated again
    _describe(engine, item)
    assert engine.stated[0]["statements"][0]["differences"] == list(found)


def test_a_server_that_did_not_list_its_tools_differs_in_nothing() -> None:
    assert [listed_digest(i) for i in (None, {}, _listed("a") | {"error": "x"})] == [
        None,
        None,
        None,
    ]


@pytest.mark.spec("ARBORA-FLEET-R022")
def test_an_unchanged_connector_states_nothing() -> None:
    engine = _Engine()
    known = _item(ALPHA, held=_held(ALPHA.name), sent=False)
    assert _describe(engine, known)[1] == {} and engine.stated == []
    # The engine wants the statement again for a pack that was just imported, one that
    # nobody stated, one that says something else now, and one it did not answer about.
    for item in (
        _item(ALPHA, held=_held(ALPHA.name), sent=True),
        _item(ALPHA, held=_held(ALPHA.name, catalog="undescribed"), sent=False),
        _item(ALPHA, held=_held(ALPHA.name, evidence_digest="b" * 64), sent=False),
        _item(ALPHA, held=SimpleNamespace(head=None), sent=False),
    ):
        engine.stated.clear()
        _describe(engine, item)
        assert len(engine.stated) == 1


@pytest.mark.spec("ARBORA-FLEET-R022", "ARBORA-FLEET-R002.7")
def test_the_digest_covers_what_was_admitted_and_nothing_of_the_start() -> None:
    of = (TENANT, "c", "1.0.0", (_receipt("a"), _receipt("b")))
    digest = evidence_digest(*of)
    later = (_receipt("b", generation=7), _receipt("a", generation=7))
    assert evidence_digest(TENANT, "c", "1.0.0", later) == digest
    others = [
        ("other", *of[1:]),
        (TENANT, "d", *of[2:]),
        (TENANT, "c", "1.0.1", of[3]),
        (*of[:3], (_receipt("a"), _receipt("b", "1.1.0"))),
        (*of[:3], ()),
    ]
    assert len({digest, *(evidence_digest(*other) for other in others)}) == 6


@pytest.mark.spec("ARBORA-FLEET-R041.17.2")
def test_a_refused_statement_fails_its_connector_with_the_code() -> None:
    fleet, refused = _describe(
        _Engine(alpha="PACK_DIGEST_MISMATCH"), _item(ALPHA), _item(BETA)
    )
    assert list(refused) == [ALPHA.name]
    report = fleet.surfaces[ALPHA.name]
    assert "PACK_DIGEST_MISMATCH" in report["catalog_error"]
    # The state, and the code that the status, the metric and the page read.
    assert failure_state(report, refused[ALPHA.name]) == (
        "catalog_refused",
        "PACK_DIGEST_MISMATCH",
    )
    failed = {ALPHA.name: f"OnboardingStepRefused: {refused[ALPHA.name]}"}
    assert rejection_codes(failed) == {ALPHA.name: "PACK_DIGEST_MISMATCH"}


@pytest.mark.spec("ARBORA-FLEET-R041.17.2")
def test_a_catalog_that_the_engine_could_not_write_is_named() -> None:
    waits = _held(ALPHA.name, catalog="waiting", failed_attempt="SHACL_VIOLATION")
    fleet, refused = _describe(_Engine(), _item(ALPHA, held=waits, sent=False))
    assert refused == {}  # its tools stay served
    assert fleet.surfaces[ALPHA.name]["catalog_error"] == "SHACL_VIOLATION"


DECLARATION = {
    "sources": [
        {"source_id": "notes", "record_type": "note", "tools": []},
        {"source_id": "changes", "record_type": "raw_change_row", "tools": []},
        {"source_id": "incidents", "record_type": "Incident", "tools": []},
    ],
    "schema_mappings": {"note": {"ontology_class": "Note", "fields": {"color": {}}}},
}
GAPS = {"unmapped_fields": {"notes": ["color"]}, "sources_without_class": ["changes"]}


@pytest.mark.spec("ARBORA-FLEET-R041.17.3")
def test_a_source_without_a_class_is_named() -> None:
    assert catalog_gaps(_pack(DECLARATION)) == GAPS


@pytest.mark.spec("ARBORA-FLEET-R041.17")
def test_the_report_names_what_the_catalog_cannot_hold() -> None:
    item = _item(ALPHA)
    item.pack = _pack(DECLARATION)
    fleet, _refused = _describe(_Engine(), item)
    assert fleet.surfaces[ALPHA.name].items() >= GAPS.items()


REAL_PACKS = Path(__file__).parents[1] / "fixtures" / "catalog_packs"


@pytest.mark.parametrize(
    ("connector", "gap"),
    [
        ("nextcloud-agent", "unmapped_fields"),
        ("dockerhub-api", "unmapped_fields"),
        ("vaultwarden-mcp", "sources_without_class"),
    ],
)
@pytest.mark.spec("ARBORA-FLEET-R041.17.3")
def test_the_gaps_of_a_published_connector_are_named(connector: str, gap: str) -> None:
    declaration = json.loads((REAL_PACKS / f"{connector}.resources.json").read_bytes())
    turtle = (REAL_PACKS / f"{connector}.ttl").read_bytes()
    assert gap in catalog_gaps(_pack(declaration, turtle))


@pytest.mark.spec("ARBORA-FLEET-R002.7")
def test_ntriples_escape_literals_and_dedupe() -> None:
    literal = ("urn:a", "urn:p", ('say "hi"\n',))
    text = to_ntriples([literal, literal, ("urn:a", "urn:q", "urn:b")])
    assert text.splitlines() == [
        '<urn:a> <urn:p> "say \\"hi\\"\\n" .',
        "<urn:a> <urn:q> <urn:b> .",
    ]
    with pytest.raises(ValueError, match="not an IRI"):
        to_ntriples([("urn:a> <urn:b> <urn:c> .\n<urn:victim", "urn:p", "urn:b")])
