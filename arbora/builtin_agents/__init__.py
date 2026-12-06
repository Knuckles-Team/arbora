"""The built-in agent catalog: what arbora ships, validated at import.

Tier-1 and tier-2 agents are registered per tenant as ``AgentLibrary`` records
through the served library operations by the host's registrar
(:class:`arbora.api.domain.agent_host.builtin_agent.BuiltinAgentRegistrar`,
ARBORA-BUILTIN-R002); tier-3 forge templates are starting material for the
forge agent, seeded from the public community directory (grok-bot.directory).
The catalog data is package data and fails closed: a malformed record raises
:class:`CatalogError` at import rather than serve a broken agent. This package
stays data-only: it imports nothing else of arbora, so the ``api`` unit can
depend on it without a cycle.
"""

from __future__ import annotations

from arbora.builtin_agents.catalog import (
    ALLOWED_REQUIRES,
    BUILTIN_AGENTS,
    CATALOG,
    CATALOG_VERSION,
    FORGE_TEMPLATES,
    BuiltinAgentSpec,
    Catalog,
    CatalogError,
    ForgeTemplate,
    TemplateSource,
    load_catalog,
)

__all__ = [
    "ALLOWED_REQUIRES",
    "BUILTIN_AGENTS",
    "BuiltinAgentSpec",
    "CATALOG",
    "CATALOG_VERSION",
    "FORGE_TEMPLATES",
    "Catalog",
    "CatalogError",
    "ForgeTemplate",
    "TemplateSource",
    "load_catalog",
]
