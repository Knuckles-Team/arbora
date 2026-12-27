"""The built-in agent catalog: validated package data (ARBORA-BUILTIN-R001).

Every tier-1 and tier-2 agent the host ships is one record here, with its
role, mission, prompt document, connector capability requirements, triggers,
guardrails and the public directory evidence it was derived from. Tier-3
forge templates are the long-tail starting material the forge agent drafts
from. :func:`load_catalog` validates the whole document at import: unique
kebab-case ids, tiers within 1-3, a prompt document on disk per agent and
provenance per template. A violation raises :class:`CatalogError` and the
host fails closed rather than serve a broken agent.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from typing import Any

_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,63}$")

#: The connector capability classes a catalog record may require. Binding a
#: class to a concrete connector namespace is deployment-time fleet discovery,
#: not catalog data.
ALLOWED_REQUIRES = frozenset(
    {
        "agent-library-write",
        "blender",
        "browser",
        "calendar",
        "ci",
        "containers",
        "crm",
        "docs",
        "drive",
        "email",
        "feeds",
        "files",
        "finance",
        "git",
        "graph",
        "hosts",
        "identity",
        "image-gen",
        "itsm",
        "maps",
        "marketplace",
        "memory",
        "messaging",
        "papers",
        "prompts",
        "registry",
        "search",
        "secrets",
        "sheets",
        "social",
        "telemetry",
        "traces",
        "tunnels",
        "video-gen",
        "voice",
        "web",
        "workstreams",
    }
)

#: The hosted intent tools an agent in a run can be given; its record names which.
RUN_TOOLS = ("find", "act", "ask")

#: The tools of a folder run. The client does each step; arbora has none of them itself.
FOLDER_TOOLS = (
    "read_file",
    "list_files",
    "search_files",
    "edit_file",
    "write_file",
    "run_command",
)

_AGENT_KEYS = frozenset(
    {
        "agent_id",
        "tier",
        "role",
        "mission",
        "prompt",
        "tools",
        "requires",
        "triggers",
        "guardrails",
        "evidence",
    }
)
_TEMPLATE_KEYS = frozenset(
    {"template_id", "name", "domain", "mission", "starter", "requires", "source"}
)
_SOURCE_KEYS = frozenset({"bot", "rank", "installs"})
_DOCUMENT_KEYS = frozenset({"catalog_version", "agents", "forge_templates"})


class CatalogError(ValueError):
    """The catalog data is malformed; the host fails closed instead of serving it."""


@dataclass(frozen=True, slots=True)
class BuiltinAgentSpec:
    """One built-in agent: what it is, what it needs and why it exists."""

    agent_id: str
    tier: int
    role: str
    mission: str
    prompt: str
    tools: tuple[str, ...]
    requires: tuple[str, ...]
    triggers: tuple[str, ...]
    guardrails: tuple[str, ...]
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TemplateSource:
    """The public directory listing a forge template was seeded from."""

    bot: str
    rank: int
    installs: int


@dataclass(frozen=True, slots=True)
class ForgeTemplate:
    """One tier-3 starting template the forge agent drafts a new agent from."""

    template_id: str
    name: str
    domain: str
    mission: str
    starter: str
    requires: tuple[str, ...]
    source: TemplateSource


@dataclass(frozen=True, slots=True)
class Catalog:
    """The validated catalog: the agents and the template seeds beside them."""

    catalog_version: str
    agents: tuple[BuiltinAgentSpec, ...]
    forge_templates: tuple[ForgeTemplate, ...]


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_keys(record: Mapping[str, Any], keys: frozenset[str], label: str) -> None:
    if set(record) != keys:
        missing = sorted(keys - set(record))
        unknown = sorted(set(record) - keys)
        raise CatalogError(f"{label}: missing {missing}, unknown {unknown}")


def _text(record: Mapping[str, Any], field: str, label: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{label}: {field} must be a non-empty string")
    return value


def _strings(record: Mapping[str, Any], field: str, label: str) -> tuple[str, ...]:
    value = record.get(field)
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise CatalogError(f"{label}: {field} must be a list of non-empty strings")
    return tuple(value)


def _requires(record: Mapping[str, Any], label: str) -> tuple[str, ...]:
    value = record.get("requires")
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise CatalogError(f"{label}: requires must be a list of capability classes")
    unknown = sorted(set(value) - ALLOWED_REQUIRES)
    if unknown:
        raise CatalogError(f"{label}: requires names unknown classes {unknown}")
    return tuple(value)


def _tools(record: Mapping[str, Any], label: str) -> tuple[str, ...]:
    tools = _strings(record, "tools", label)
    known = {*RUN_TOOLS, *FOLDER_TOOLS}
    if not tools or not set(tools) <= known:
        raise CatalogError(f"{label}: tools must be some of {sorted(known)}")
    return tools


def _parse_agent(record: Any) -> BuiltinAgentSpec:
    if not isinstance(record, Mapping):
        raise CatalogError(f"agent {record!r}: an agent record must be an object")
    label = f"agent {record.get('agent_id', record)!r}"
    _require_keys(record, _AGENT_KEYS, label)
    agent_id = _text(record, "agent_id", label)
    if not _ID_RE.match(agent_id):
        raise CatalogError(f"{label}: agent_id must be kebab-case")
    tier = record["tier"]
    if not _is_int(tier) or tier not in (1, 2):
        raise CatalogError(f"{label}: tier must be 1 or 2")
    prompt = _text(record, "prompt", label)
    if prompt != f"builtin-{agent_id}":
        raise CatalogError(f"{label}: prompt must be builtin-{agent_id}")
    requires = _requires(record, label)
    if not requires:
        raise CatalogError(f"{label}: requires must not be empty")
    triggers = _strings(record, "triggers", label)
    guardrails = _strings(record, "guardrails", label)
    evidence = _strings(record, "evidence", label)
    if not triggers or not guardrails or not evidence:
        raise CatalogError(
            f"{label}: triggers, guardrails and evidence must not be empty"
        )
    return BuiltinAgentSpec(
        agent_id=agent_id,
        tier=tier,
        role=_text(record, "role", label),
        mission=_text(record, "mission", label),
        prompt=prompt,
        tools=_tools(record, label),
        requires=requires,
        triggers=triggers,
        guardrails=guardrails,
        evidence=evidence,
    )


def _parse_template(record: Any) -> ForgeTemplate:
    if not isinstance(record, Mapping):
        raise CatalogError(f"template {record!r}: a template record must be an object")
    label = f"template {record.get('template_id', record)!r}"
    _require_keys(record, _TEMPLATE_KEYS, label)
    template_id = _text(record, "template_id", label)
    if not _ID_RE.match(template_id):
        raise CatalogError(f"{label}: template_id must be kebab-case")
    source = record["source"]
    if not isinstance(source, Mapping):
        raise CatalogError(f"{label}: source must be an object")
    _require_keys(source, _SOURCE_KEYS, label)
    rank, installs = source["rank"], source["installs"]
    if not _is_int(rank) or rank < 1:
        raise CatalogError(f"{label}: source.rank must be an integer of 1 or more")
    if not _is_int(installs) or installs < 0:
        raise CatalogError(f"{label}: source.installs must be an integer of 0 or more")
    return ForgeTemplate(
        template_id=template_id,
        name=_text(record, "name", label),
        domain=_text(record, "domain", label),
        mission=_text(record, "mission", label),
        starter=_text(record, "starter", label),
        requires=_requires(record, label),
        source=TemplateSource(
            bot=_text(source, "bot", label), rank=rank, installs=installs
        ),
    )


def _prompt_documents() -> Any:
    return resources.files("arbora") / "prompts"


def prompt_directive(agent_id: str, prompt: str) -> str:
    """The directive of a shipped prompt document, or :class:`CatalogError`."""
    path = _prompt_documents() / f"{prompt}.json"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CatalogError(
            f"agent {agent_id!r}: prompt document {prompt}.json is missing or malformed"
        ) from exc
    if not isinstance(document, Mapping):
        raise CatalogError(
            f"agent {agent_id!r}: prompt document {prompt}.json must be a JSON object"
        )
    instructions = document.get("instructions")
    directive = (
        instructions.get("core_directive")
        if isinstance(instructions, Mapping)
        else None
    )
    if not isinstance(directive, str) or not directive.strip():
        raise CatalogError(
            f"agent {agent_id!r}: prompt document {prompt}.json "
            "carries no core_directive"
        )
    return directive


def _unique(ids: list[str], label: str) -> None:
    seen = set()
    for item in ids:
        if item in seen:
            raise CatalogError(f"{label}: {item} is duplicated")
        seen.add(item)


def load_catalog(document: Mapping[str, Any] | None = None) -> Catalog:
    """The validated catalog; ``None`` reads the shipped package data.

    A malformed document raises :class:`CatalogError` naming the offending
    record. The caller's tenant state is unaffected: validation is pure.
    """
    if document is None:
        try:
            document = json.loads(
                (resources.files("arbora.builtin_agents") / "catalog.json").read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, ValueError) as exc:
            raise CatalogError("catalog.json is missing or malformed") from exc
    if not isinstance(document, Mapping):
        raise CatalogError("the catalog document must be an object")
    _require_keys(document, _DOCUMENT_KEYS, "catalog")
    version = document["catalog_version"]
    if not isinstance(version, str) or not version.strip():
        raise CatalogError("catalog_version must be a non-empty string")
    rows = document["agents"]
    seeds = document["forge_templates"]
    if not isinstance(rows, list) or not isinstance(seeds, list):
        raise CatalogError("agents and forge_templates must be arrays")
    agents = tuple(_parse_agent(row) for row in rows)
    templates = tuple(_parse_template(row) for row in seeds)
    agent_ids = [spec.agent_id for spec in agents]
    template_ids = [template.template_id for template in templates]
    _unique(agent_ids, "catalog")
    _unique(template_ids, "catalog")
    clash = sorted(set(agent_ids) & set(template_ids))
    if clash:
        raise CatalogError(f"catalog: ids clash between agents and templates: {clash}")
    for spec in agents:
        prompt_directive(spec.agent_id, spec.prompt)
    return Catalog(version, agents, templates)


#: The shipped catalog, validated once at import so a malformed file fails
#: the host at startup instead of serving a broken agent.
CATALOG = load_catalog()

BUILTIN_AGENTS: tuple[BuiltinAgentSpec, ...] = CATALOG.agents
FORGE_TEMPLATES: tuple[ForgeTemplate, ...] = CATALOG.forge_templates
CATALOG_VERSION: str = CATALOG.catalog_version
#: The agents that can start only in the folder of a person.
FOLDER_AGENTS: frozenset[str] = frozenset(
    spec.agent_id
    for spec in BUILTIN_AGENTS
    if not set(FOLDER_TOOLS).isdisjoint(spec.tools)
)

__all__ = [
    "ALLOWED_REQUIRES",
    "BUILTIN_AGENTS",
    "BuiltinAgentSpec",
    "CATALOG",
    "CATALOG_VERSION",
    "Catalog",
    "CatalogError",
    "FOLDER_AGENTS",
    "FORGE_TEMPLATES",
    "ForgeTemplate",
    "TemplateSource",
    "load_catalog",
]
