"""The built-in catalog is validated data (ARBORA-BUILTIN-R001)."""

from __future__ import annotations

import copy
import json
from importlib import resources
from typing import Any

import pytest

from arbora.builtin_agents import (
    ALLOWED_REQUIRES,
    BUILTIN_AGENTS,
    FORGE_TEMPLATES,
    CatalogError,
    load_catalog,
)

pytestmark = pytest.mark.spec("ARBORA-BUILTIN-R001")


def _document() -> dict[str, Any]:
    """The shipped catalog document, fresh for each malformed-data variant."""
    path = resources.files("arbora.builtin_agents") / "catalog.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.spec("ARBORA-BUILTIN-R001")
def test_the_catalog_loads_with_unique_valid_definitions() -> None:
    catalog = load_catalog()
    assert len(catalog.agents) == 21
    assert sum(1 for spec in catalog.agents if spec.tier == 1) == 5
    assert sum(1 for spec in catalog.agents if spec.tier == 2) == 16
    assert len(catalog.forge_templates) == 20
    agent_ids = [spec.agent_id for spec in catalog.agents]
    assert len(set(agent_ids)) == len(agent_ids)
    template_ids = [template.template_id for template in catalog.forge_templates]
    assert len(set(template_ids)) == len(template_ids)
    assert not set(agent_ids) & set(template_ids)
    # The import-time catalog is the shipped one.
    assert BUILTIN_AGENTS == catalog.agents
    assert FORGE_TEMPLATES == catalog.forge_templates
    for spec in catalog.agents:
        assert spec.prompt == f"builtin-{spec.agent_id}"
        assert spec.requires and set(spec.requires) <= ALLOWED_REQUIRES
        assert spec.triggers and spec.guardrails
        assert spec.evidence
        assert all(map(sourced, spec.evidence))
    for template in catalog.forge_templates:
        assert template.source.bot
        assert template.source.rank >= 1
        assert template.source.installs >= 0
        assert set(template.requires) <= ALLOWED_REQUIRES


@pytest.mark.spec("ARBORA-BUILTIN-R001")
def test_a_duplicate_agent_id_raises_catalog_error() -> None:
    document = _document()
    document["agents"][1] = copy.deepcopy(document["agents"][0])
    with pytest.raises(CatalogError, match="duplicated"):
        load_catalog(document)

    document = _document()
    document["agents"][0]["tier"] = 3
    with pytest.raises(CatalogError, match="tier"):
        load_catalog(document)

    document = _document()
    document["agents"][0]["requires"] = ["teleportation"]
    with pytest.raises(CatalogError, match="unknown classes"):
        load_catalog(document)

    document = _document()
    document["agents"][0]["agent_id"] = "Not Kebab Case"
    with pytest.raises(CatalogError, match="kebab-case"):
        load_catalog(document)

    document = _document()
    document["forge_templates"][0]["template_id"] = document["forge_templates"][1][
        "template_id"
    ]
    with pytest.raises(CatalogError, match="duplicated"):
        load_catalog(document)

    document = _document()
    document["forge_templates"][0]["source"]["rank"] = 0
    with pytest.raises(CatalogError, match="rank"):
        load_catalog(document)

    document = _document()
    document["agents"][0]["secret"] = "an unknown key"
    with pytest.raises(CatalogError, match="unknown"):
        load_catalog(document)


@pytest.mark.spec("ARBORA-BUILTIN-R001", "ARBORA-BUILTIN-R004")
def test_every_agent_definition_owns_a_prompt_document() -> None:
    prompts = resources.files("arbora") / "prompts"
    for spec in BUILTIN_AGENTS:
        path = prompts / f"{spec.prompt}.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        assert document["metadata"]["topic"] == "builtin-agent"
        assert {"prompt", "builtin-agent"} <= set(document["tags"])
        assert document["identity"]["role"] and document["identity"]["goal"]
        directive = document["instructions"]["core_directive"]
        assert directive.strip()
        assert any(
            tool in directive
            for tool in ("`ask`", "`find`", "`act`", "`agents.plan_run`")
        )
        assert document["serves"] == f"Agent:{spec.agent_id}"

    # A catalog agent whose prompt document is missing fails the import check.
    document = _document()
    document["agents"][0]["agent_id"] = "no-such-agent"
    document["agents"][0]["prompt"] = "builtin-no-such-agent"
    with pytest.raises(CatalogError, match="missing or malformed"):
        load_catalog(document)


@pytest.mark.spec("ARBORA-BUILTIN-R006")
def test_the_home_infra_agent_is_a_catalog_entry_with_a_served_prompt() -> None:
    spec = next(a for a in BUILTIN_AGENTS if a.agent_id == "home-infra")
    assert spec.tier == 2
    assert {"hosts", "containers", "tunnels"} <= set(spec.requires)
    assert any("approval" in line and "receipt" in line for line in spec.guardrails)
    path = resources.files("arbora") / "prompts" / f"{spec.prompt}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["serves"] == "Agent:home-infra"
    assert document["metadata"]["topic"] == "builtin-agent"
    directive = document["instructions"]["core_directive"]
    assert "never apply a write on your own" in directive
    assert "exemption" in directive  # the prompt grants no exemption of its own


def sourced(line: str) -> bool:
    """An evidence line names its public directory listing or a use case."""
    return any(
        mark in line
        for mark in ("public directory", "ecosystem use case", "owner use case")
    )
