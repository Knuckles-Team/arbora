"""The catalog is a served read (ARBORA-BUILTIN-R005)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.steps import VerifiedCaller, require_scopes, validate_params
from arbora.api.ops import builtin_agents
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect
from arbora.security.operation_result import OpError
from tests.builtin_agents.providers import context_providing as _context

pytestmark = pytest.mark.spec("ARBORA-BUILTIN-R005")

_OP = builtin_agents.operations()[0]


def _caller(scopes: frozenset[str]) -> VerifiedCaller:
    """One verified service caller carrying exactly ``scopes``."""
    return VerifiedCaller(
        principal="svc-builtin-test",
        tenant="tenant:one",
        effective_scopes=scopes,
        engine_claims={},
        principal_kind="service",
        authenticated=True,
        delegated=False,
        credential_kind="bearer",
        policy_revision="p1",
        request_id="request:builtin-agents",
    )


@pytest.mark.spec("ARBORA-BUILTIN-R005")
def test_the_registry_serves_builtin_agents_list() -> None:
    registry = get_registry()
    op = registry.get("builtin.agents.list")
    assert op is not None
    assert op.id == _OP.id
    assert op.scopes == {"agent:library-read"}
    assert op.effect == Effect.READ
    assert builtin_agents.READ_SCOPE == "agent:library-read"


def _cites_evidence(lines: list[str]) -> bool:
    """True when every evidence line cites a public directory rank or an ecosystem use case."""
    return all("public directory" in x or "ecosystem use case" in x for x in lines)


@pytest.mark.spec("ARBORA-BUILTIN-R005")
async def test_the_handler_returns_agents_and_templates_by_tier() -> None:
    context = _context()
    full = await builtin_agents.handle_builtin_agents_list(context, {"tier": None}, _OP)
    value = full["value"]
    assert value["catalog_version"]
    assert len(value["agents"]) == 23
    assert len(value["forge_templates"]) == 20
    assert {record["tier"] for record in value["agents"]} == {1, 2}
    for record in value["agents"]:
        assert record["requires"] and record["guardrails"] and record["evidence"]
        assert _cites_evidence(record["evidence"])
    for template in value["forge_templates"]:
        assert template["tier"] == 3
        assert template["source"]["bot"]
        assert template["source"]["rank"] >= 1
        assert template["source"]["installs"] >= 0

    one = await builtin_agents.handle_builtin_agents_list(context, {"tier": 1}, _OP)
    assert [record["agent_id"] for record in one["value"]["agents"]] == [
        "fleet-ops",
        "chief-of-staff",
        "forge",
        "context-steward",
        "rebuild-kit",
    ]
    assert one["value"]["forge_templates"] == []

    three = await builtin_agents.handle_builtin_agents_list(context, {"tier": 3}, _OP)
    assert three["value"]["agents"] == []
    assert len(three["value"]["forge_templates"]) == 20


@pytest.mark.spec("ARBORA-BUILTIN-R005")
def test_a_caller_without_the_read_scope_is_refused_before_the_handler() -> None:
    # The pipeline runs require_scopes in its authority step before any
    # effect, so an unscoped caller never reaches the handler body.
    refusal = require_scopes(_OP, _caller(frozenset()))
    assert refusal is not None
    assert refusal.code == "SCOPE_REQUIRED"
    assert refusal.details == {"missing_scopes": ["agent:library-read"]}

    assert require_scopes(_OP, _caller(frozenset({builtin_agents.READ_SCOPE}))) is None


@pytest.mark.spec("ARBORA-BUILTIN-R005")
def test_an_out_of_range_tier_is_refused() -> None:
    for tier in (0, 4):
        outcome = validate_params(_OP, {"tier": tier}, None)
        assert isinstance(outcome, OpError)
        assert outcome.code == "INVALID_ARGUMENT"
        assert outcome.details == {"fields": ["tier"]}
    # No filter and a valid tier validate through the params model.
    default = validate_params(_OP, {}, None)
    assert isinstance(default, builtin_agents.ListParams)
    assert default.tier is None
    valid = validate_params(_OP, {"tier": 2}, None)
    assert isinstance(valid, builtin_agents.ListParams)
    assert valid.tier == 2
