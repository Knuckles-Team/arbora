"""Agent rows: every built-in agent and every forge template has exactly one requirement row."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

# spec: ARBORA-BUILTIN-R011, ARBORA-BUILTIN-R012, ARBORA-BUILTIN-R013, ARBORA-BUILTIN-R014, ARBORA-BUILTIN-R015, ARBORA-BUILTIN-R016, ARBORA-BUILTIN-R021, ARBORA-BUILTIN-R022, ARBORA-BUILTIN-R023, ARBORA-BUILTIN-R024, ARBORA-BUILTIN-R025, ARBORA-BUILTIN-R026, ARBORA-BUILTIN-R027, ARBORA-BUILTIN-R028, ARBORA-BUILTIN-R029, ARBORA-BUILTIN-R030, ARBORA-BUILTIN-R031, ARBORA-BUILTIN-R032, ARBORA-BUILTIN-R033, ARBORA-BUILTIN-R034, ARBORA-BUILTIN-R035, ARBORA-BUILTIN-R036, ARBORA-BUILTIN-R037, ARBORA-BUILTIN-R040, ARBORA-BUILTIN-R041, ARBORA-BUILTIN-R042, ARBORA-BUILTIN-R043, ARBORA-BUILTIN-R044, ARBORA-BUILTIN-R045, ARBORA-BUILTIN-R046, ARBORA-BUILTIN-R047, ARBORA-BUILTIN-R048, ARBORA-BUILTIN-R049, ARBORA-BUILTIN-R050, ARBORA-BUILTIN-R051, ARBORA-BUILTIN-R052, ARBORA-BUILTIN-R053, ARBORA-BUILTIN-R054, ARBORA-BUILTIN-R055, ARBORA-BUILTIN-R056, ARBORA-BUILTIN-R057, ARBORA-BUILTIN-R058, ARBORA-BUILTIN-R059, ARBORA-BUILTIN-R060

ROOT = Path(__file__).resolve().parents[2]
CATALOG = json.loads(
    (ROOT / "arbora" / "builtin_agents" / "catalog.json").read_text(encoding="utf-8")
)
AGENTS = {record["agent_id"]: record for record in CATALOG["agents"]}
TEMPLATES = {record["template_id"]: record for record in CATALOG["forge_templates"]}
ROW = re.compile(
    r"^\| `([A-Z0-9.-]+)` \|.*?Agent (builtin|template): `([^`\s]+)`.*$", re.MULTILINE
)
CLASS = re.compile(r"`([a-z][a-z-]*)`")


def _rows() -> dict[tuple[str, str], list[str]]:
    rows: dict[tuple[str, str], list[str]] = {}
    for path in sorted((ROOT / "specs").glob("*/requirements.md")):
        for match in ROW.finditer(path.read_text(encoding="utf-8")):
            rows.setdefault((match.group(2), match.group(3)), []).append(match.group(0))
    return rows


def _uses(row: str) -> set[str]:
    start = row.find("Uses:")
    end = row.find("May change:", start)
    return set(CLASS.findall(row[start:end]))


@pytest.mark.parametrize(
    ("kind", "identifier"),
    [("builtin", a) for a in sorted(AGENTS)]
    + [("template", t) for t in sorted(TEMPLATES)],
)
def test_every_catalog_agent_and_template_has_exactly_one_row(
    kind: str, identifier: str
) -> None:
    assert len(_rows().get((kind, identifier), [])) == 1


def test_every_agent_row_names_a_catalog_record() -> None:
    known = {("builtin", a) for a in AGENTS} | {("template", t) for t in TEMPLATES}
    assert sorted(set(_rows()) - known) == []


@pytest.mark.parametrize("identifier", sorted(AGENTS))
def test_a_builtin_row_uses_the_capability_classes_the_record_requires(
    identifier: str,
) -> None:
    row = _rows()[("builtin", identifier)][0]
    required = set(AGENTS[identifier]["requires"])
    assert required <= _uses(row) | {identifier}, sorted(required - _uses(row))


@pytest.mark.parametrize("identifier", sorted(TEMPLATES))
def test_a_template_row_uses_the_capability_classes_the_seed_requires(
    identifier: str,
) -> None:
    row = _rows()[("template", identifier)][0]
    assert set(TEMPLATES[identifier]["requires"]) <= _uses(row)
