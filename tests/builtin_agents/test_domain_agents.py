"""Cross-connector domain agents declare capabilities and name only served operations (ARBORA-BUILTIN-R010 to R016)."""

from __future__ import annotations

import copy
import json
import re
from importlib import resources
from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.builtin_agents import (
    ALLOWED_REQUIRES,
    BUILTIN_AGENTS,
    CatalogError,
    load_catalog,
)

#: A built-in agent declares capability classes; a connector or product name in its
#: prompt or catalog record would bind it to one deployment.
_NAMED_SYSTEMS = (
    "servicenow",
    "gitlab",
    "github",
    "keycloak",
    "okta",
    "vaultwarden",
    "openbao",
    "scholarx",
    "freshrss",
    "searxng",
    "webarchiver",
    "archivebox",
    "emerald",
    "mealie",
    "nextcloud",
    "grafana",
    "langfuse",
    "-mcp",
    "-agent ",
)
_SECTIONS = ("GOAL", "HOW TO WORK", "EVIDENCE", "NEVER", "STOP AND ASK")
_DIRECTIVE_OP = re.compile(r"`([a-z_]+(?:\.[a-z_]+)+)`")

#: agent id -> (spec row, required capability classes, phrases the directive must carry).
_AGENTS: dict[str, tuple[str, set[str], tuple[str, ...]]] = {
    "incident-investigator": (
        "ARBORA-BUILTIN-R011",
        {"itsm", "git", "telemetry", "graph"},
        (
            "Do not call `entity.approve_link`",
            "Change, assign, resolve or close an incident",
            "plan_ref",
            "never executed by you",
        ),
    ),
    "research-loop": (
        "ARBORA-BUILTIN-R012",
        {"search", "web", "papers", "feeds", "graph"},
        (
            "two independent sources",
            "single-source",
            "Work around a login",
            "read time",
        ),
    ),
    "market-strategist": (
        "ARBORA-BUILTIN-R013",
        {"finance", "web", "graph"},
        (
            "never place an order",
            "Place, confirm, route, amend or cancel an order",
            "abstain reason",
            "Present paper results as live results",
        ),
    ),
    "evolution-steward": (
        "ARBORA-BUILTIN-R014",
        {"traces", "registry", "git", "graph"},
        (
            "you do not call it",
            "never apply a change",
            "Apply, merge or deploy a change",
            "lower an evaluation bar",
        ),
    ),
    "access-steward": (
        "ARBORA-BUILTIN-R015",
        {"identity", "secrets", "messaging"},
        (
            "never read a secret value",
            "Delete an account; propose disabling it first",
            "plan_ref",
            "unchecked, never as clean",
        ),
    ),
    "code-cartographer": (
        "ARBORA-BUILTIN-R016",
        {"git", "graph"},
        (
            "you never write it",
            "Write, edit, commit, push or open a change",
            "can not index a repository on request",
            "name match",
        ),
    ),
}


def _document() -> dict[str, Any]:
    path = resources.files("arbora.builtin_agents") / "catalog.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _prompt(agent_id: str) -> dict[str, Any]:
    path = resources.files("arbora") / "prompts" / f"builtin-{agent_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _named_operations(directive: str) -> set[str]:
    return set(_DIRECTIVE_OP.findall(directive))


def _unserved_operations(directive: str) -> list[str]:
    registry = get_registry()
    return sorted(op for op in _named_operations(directive) if registry.get(op) is None)


def _check_domain_agent(agent_id: str) -> None:
    _, requires, phrases = _AGENTS[agent_id]
    spec = next(s for s in BUILTIN_AGENTS if s.agent_id == agent_id)
    assert spec.tier == 2
    assert set(spec.requires) == requires
    assert spec.triggers and spec.guardrails
    assert all("ecosystem use case" in line for line in spec.evidence)
    document = _prompt(agent_id)
    assert document["serves"] == f"Agent:{agent_id}"
    assert {"prompt", "builtin-agent", "tier-2"} <= set(document["tags"])
    directive = document["instructions"]["core_directive"]
    for section in _SECTIONS:
        assert f"\n{section}\n" in directive, section
    for phrase in phrases:
        assert phrase in directive, phrase
    assert any(tool in directive for tool in ("`ask`", "`find`", "`act`"))
    blob = (directive + json.dumps(spec.guardrails) + spec.mission).lower()
    for name in _NAMED_SYSTEMS:
        assert name not in blob, name
    assert _named_operations(directive), "the directive names at least one operation"
    assert _unserved_operations(directive) == []


@pytest.mark.spec("ARBORA-BUILTIN-R010")
def test_the_new_capability_classes_load_and_unknown_ones_are_still_refused() -> None:
    assert {"itsm", "identity", "secrets", "papers", "feeds"} <= ALLOWED_REQUIRES
    document = _document()
    document["agents"][0] = copy.deepcopy(document["agents"][0])
    document["agents"][0]["requires"] = [
        "itsm",
        "identity",
        "secrets",
        "papers",
        "feeds",
    ]
    assert load_catalog(document).agents[0].requires[0] == "itsm"
    document["agents"][0]["requires"] = ["itsm", "ticketing-of-one-vendor"]
    with pytest.raises(CatalogError, match="ticketing-of-one-vendor"):
        load_catalog(document)


@pytest.mark.spec("ARBORA-BUILTIN-R011")
def test_the_incident_investigator_reads_first_and_proposes_playbooks() -> None:
    _check_domain_agent("incident-investigator")


@pytest.mark.spec("ARBORA-BUILTIN-R012")
def test_the_research_loop_cross_checks_and_stores_with_provenance() -> None:
    _check_domain_agent("research-loop")


@pytest.mark.spec("ARBORA-BUILTIN-R013")
def test_the_market_strategist_proposes_and_never_places_orders() -> None:
    _check_domain_agent("market-strategist")
    directive = _prompt("market-strategist")["instructions"]["core_directive"]
    assert "order.proposal.confirm" not in directive


@pytest.mark.spec("ARBORA-BUILTIN-R014")
def test_the_evolution_steward_proposes_and_never_approves() -> None:
    _check_domain_agent("evolution-steward")


@pytest.mark.spec("ARBORA-BUILTIN-R015")
def test_the_access_steward_proposes_and_never_prints_a_credential() -> None:
    _check_domain_agent("access-steward")


@pytest.mark.spec("ARBORA-BUILTIN-R016")
def test_the_code_cartographer_reads_code_and_never_writes_it() -> None:
    _check_domain_agent("code-cartographer")


@pytest.mark.spec("ARBORA-BUILTIN-R011")
def test_a_directive_naming_an_unserved_operation_is_caught() -> None:
    directive = "Read with `incidents.list`, then `incidents.close_everything`."
    assert _unserved_operations(directive) == ["incidents.close_everything"]
