"""The publications Arbora ships: built-in content that runs unattended (ARBORA-FLEET-R015.8).

Arbora publishes its own task-plan, ranking and control-step schemas and its
deployment library at start-up. That is built-in content like the built-in packs:
it runs unattended and audited, but only when the published digest equals the
digest Arbora ships. A schema or library an operator or agent authored carries
another digest and keeps the approval hold.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType
from typing import Any

#: The action kind of a connector-pack import.
PACK_IMPORT_KIND = "connector_pack_import"

#: The first-party content packs Arbora provisions at deploy time
#: (``arbora-production-ops provision-semantic-content``): its own package,
#: meristem, the connector SDK's builder skills and the universal skills
#: library. Their imports are pre-authorized provisioning, run unattended by the
#: default policy, and never spend or meet the blast-radius budget meant for
#: fleet connector onboarding (ARBORA-FLEET-R015.7).
BUILTIN_CONTENT_PACKS: tuple[str, ...] = (
    "arbora",
    "meristem",
    "scion-sdk",
    "universal-skills",
)


def _none_configured(_target: Any) -> bool:
    return False


_configured: Callable[[Any], bool] = _none_configured


def bind_configured_servers(check: Callable[[Any], bool]) -> None:
    """Set how a server that the deployment's fleet file names is told.

    The deployment named it, so the import of its proven pack asks nobody and spends no
    budget (ARBORA-FLEET-R101.30). An approval is for a server that somebody added later.
    """
    global _configured
    _configured = check


#: The servers whose release the running onboarding pass has proven.
_proven: ContextVar[frozenset[str]] = ContextVar("proven_import", default=frozenset())


@contextmanager
def proven_import(*servers: str) -> Iterator[None]:
    """Mark the imports of the packs whose release this pass has proven."""
    token = _proven.set(frozenset(servers))
    try:
        yield
    finally:
        _proven.reset(token)


def is_configured_import(kind: Any, target: Any) -> bool:
    """Whether this imports the proven pack of a server that the deployment names.

    The name alone allows nothing: a pack decides scopes, identity and effects.
    """
    return kind == PACK_IMPORT_KIND and _imports_proven(target)


def _imports_proven(target: Any) -> bool:
    return bool(target) and target in _proven.get() and _configured(target)


def shipped_rule_fields() -> dict[str, Any]:
    """The rule fields of a shipped publication: unattended and audited.

    A zero budget disables the check: each publication is digest-bound and
    idempotent, so it neither spends nor meets the per-kind caps meant for
    operator-authored actions.
    """
    return {
        "tier": "auto_notify",
        "rate_limit": {"max": 0, "window_s": 3600},
        "blast_radius": {"max_targets": 0, "window_s": 3600},
        "origin": "builtin",
    }


def _is_deployed_pack(kind: Any, target: Any) -> bool:
    """Whether this imports a built-in pack or the pack of a configured server."""
    built_in = kind == PACK_IMPORT_KIND and target in BUILTIN_CONTENT_PACKS
    return built_in or is_configured_import(kind, target)


def spends_blast_budget(kind: Any, target: Any) -> bool:
    """Whether a decision for ``kind``/``target`` counts toward the target cap.

    A built-in pack import and the publication of a component Arbora ships leave the
    cap whole, whichever rule decided it: they are Arbora's own start-up content, so
    they must not crowd out the operator-authored targets the cap is meant for.
    """
    if _is_deployed_pack(kind, target):
        return False
    return not is_shipped_target(kind, target)


#: The action kinds of the start-up publications Arbora ships.
TASK_PLAN_PUBLISH_KIND = "agent_library.task_plan_schema_publish"
LIBRARY_PUBLISH_KIND = "agent_library.deployment_publish"
AGENTS_PUBLISH_KIND = "agent_library.shipped_agents_publish"

#: ``kind -> "module:check"``: the module that owns a kind answers whether a request
#: publishes the content Arbora ships. A kind with no entry is never built in. The
#: owners are named, not imported, so this layer stays below the modules that
#: publish.
_SHIPPED_CHECKS: Mapping[str, str] = MappingProxyType(
    {
        TASK_PLAN_PUBLISH_KIND: "arbora.api.task_plan_schema:is_shipped_schema",
        LIBRARY_PUBLISH_KIND: "arbora.deployment.assembly_library:is_shipped_library",
        AGENTS_PUBLISH_KIND: (
            "arbora.api.domain.agent_host.shipped_library:is_shipped_agents"
        ),
    }
)


#: ``kind -> "module:check"``: whether a target is a component Arbora ships.
_SHIPPED_TARGET_CHECKS: Mapping[str, str] = MappingProxyType(
    {
        TASK_PLAN_PUBLISH_KIND: "arbora.api.task_plan_schema:is_shipped_target",
        LIBRARY_PUBLISH_KIND: "arbora.deployment.assembly_library:is_shipped_target",
        AGENTS_PUBLISH_KIND: (
            "arbora.api.domain.agent_host.shipped_library:is_shipped_target"
        ),
    }
)


def is_shipped_target(kind: Any, target: Any) -> bool:
    """Whether ``target`` is a component Arbora ships under the publication ``kind``."""
    named = _SHIPPED_TARGET_CHECKS.get(str(kind))
    if named is None:
        return False
    module, _, check = named.partition(":")
    return bool(getattr(importlib.import_module(module), check)(target))


def is_shipped_publication(request: Any) -> bool:
    """Whether ``request`` publishes content Arbora ships, at its shipped digest.

    The pack of a server that the deployment names counts as shipped with it.
    """
    return is_configured_import(request.kind, request.target) or _is_shipped(request)


def _is_shipped(request: Any) -> bool:
    named = _SHIPPED_CHECKS.get(request.kind)
    if named is None:
        return False
    module, _, check = named.partition(":")
    return bool(getattr(importlib.import_module(module), check)(request))
