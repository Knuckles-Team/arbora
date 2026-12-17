"""The built-in catalog as a served read (ARBORA-BUILTIN-R005).

``builtin.agents.list`` answers from the validated package data and queries
the engine for nothing: every tier-1 and tier-2 agent definition and every
tier-3 forge template seed, optionally narrowed by ``tier``. The scope is the
existing ``agent:library-read``; a tier outside 1-3 refuses ``INVALID_ARGUMENT``
through the params model before the handler runs. Templates are tier-3
material: ``tier: 3`` serves the templates and no agents, and no filter serves
the whole catalog.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import Field

from arbora.api.ops._common import Params, build_read_op
from arbora.api.registry import OpSpec
from arbora.builtin_agents import (
    BUILTIN_AGENTS,
    CATALOG_VERSION,
    FORGE_TEMPLATES,
    BuiltinAgentSpec,
    ForgeTemplate,
)
from arbora.core.builtin_offering import Offering, offerings

READ_SCOPE = "agent:library-read"


class ListParams(Params):
    tier: int | None = Field(default=None, ge=1, le=3)


class CatalogResult(Params):
    value: dict[str, Any]


def _agent_record(spec: BuiltinAgentSpec) -> dict[str, Any]:
    """One agent definition as served data."""
    return {
        "agent_id": spec.agent_id,
        "tier": spec.tier,
        "role": spec.role,
        "mission": spec.mission,
        "prompt": spec.prompt,
        "requires": list(spec.requires),
        "triggers": list(spec.triggers),
        "guardrails": list(spec.guardrails),
        "evidence": list(spec.evidence),
    }


def _offer_fields(offer: Offering) -> dict[str, Any]:
    """Whether the agent is offered now, and the capability classes it lacks."""
    return {
        "offered": offer.offered,
        "missing_capabilities": list(offer.missing),
    }


def _template_record(template: ForgeTemplate) -> dict[str, Any]:
    """One forge template seed with its public directory provenance."""
    return {
        "template_id": template.template_id,
        "tier": 3,
        "name": template.name,
        "domain": template.domain,
        "mission": template.mission,
        "starter": template.starter,
        "requires": list(template.requires),
        "source": {
            "bot": template.source.bot,
            "rank": template.source.rank,
            "installs": template.source.installs,
        },
    }


async def handle_builtin_agents_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The catalog as data; no engine call and no caller state is read."""
    tier = params.get("tier")
    offers = offerings(BUILTIN_AGENTS, context.services.get("fleet_declarations"))
    agents = [
        {**_agent_record(spec), **_offer_fields(offers[spec.agent_id])}
        for spec in BUILTIN_AGENTS
        if tier is None or spec.tier == tier
    ]
    templates = (
        [_template_record(template) for template in FORGE_TEMPLATES]
        if tier in (None, 3)
        else []
    )
    return {
        "value": {
            "catalog_version": CATALOG_VERSION,
            "agents": agents,
            "forge_templates": templates,
        }
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="builtin.agents.list",
            summary="List the built-in agents and forge templates arbora ships",
            examples=("list the built-in agents arbora ships",),
            params=ListParams,
            result=CatalogResult,
            handler=f"{__name__}.handle_builtin_agents_list",
            scope=READ_SCOPE,
        ),
    )


specs = operations
