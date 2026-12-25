"""Everything arbora serves as content, found through the connector SDK.

Arbora's own package, the skills packages and every content-only connector
declare themselves once under ``scion_sdk.connector``;
:func:`content_providers` turns each installed declaration into the SDK's
:class:`~scion_sdk.mcp.content.ConnectorContent`, and
:func:`register_installed_content` serves them all with the SDK's own
registration (``ARBORA-FLEET-R044``):

* ``skills/<name>/SKILL.md`` as ``skill://<name>/SKILL.md`` through fastmcp's
  ``SkillsDirectoryProvider``;
* ``prompts/<name>.json`` as native fastmcp prompts with title, tags and meta;
* ``ontology/*.ttl`` and ``ontology/shapes/*.ttl`` as ``ontology://`` and
  ``shapes://`` resources.

The engine's core ontology and shapes are served from the installed
medulla package data under the fleet name ``medulla``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from fastmcp.resources import FileResource
from pydantic import AnyUrl
from scion_sdk.mcp.content import (
    ConnectorContent,
    ContentRegistration,
    finish_seed,
    register_connector_content,
)

from arbora.core.providers import content_connectors

logger = logging.getLogger(__name__)

ContentProvider = Callable[[], ConnectorContent]

#: The package and directory in which the engine wheel ships its core ontology.
EG_PACKAGE = "medulla"
EG_ONTOLOGY_DIR = "ontology"
EG_CONNECTOR = "medulla"
#: Notes how a skill writes its metadata, one line for each skill of every package. They
#: help the author of a skill; the log of a start only gets longer and slower.
_SKILL_NOTES = "fastmcp.skills._snapshot"
_SHAPES_SUFFIX = ".shapes.ttl"


def content_providers() -> tuple[ContentProvider, ...]:
    """One provider per installed package that declares content."""
    return tuple(
        (
            lambda r=resolved: ConnectorContent(
                connector=r.name,
                package_root=r.dirs.root,
                package_version=r.version,
                distribution=r.distribution,
            )
        )
        for resolved in content_connectors()
    )


def eg_core_ontology_resources(
    package: str = EG_PACKAGE, directory: str = EG_ONTOLOGY_DIR
) -> list[FileResource]:
    """The engine's core ontology and shapes, read from its package data.

    ``<dir>/*.ttl`` become ``ontology://medulla/<file>``; files named
    ``*.shapes.ttl`` and files under ``<dir>/shapes/`` become ``shapes://``.
    An engine wheel that ships no ontology data yields no resources and the
    absence is logged by name.
    """
    try:
        root = Path(str(resources.files(package) / directory))
    except (ModuleNotFoundError, TypeError):
        root = Path("/nonexistent")
    if not root.is_dir():
        logger.warning(
            "%s ships no %s data; no core ontology is served", package, directory
        )
        return []
    entries = [
        ("shapes" if path.name.endswith(_SHAPES_SUFFIX) else "ontology", path)
        for path in sorted(root.glob("*.ttl"))
    ] + [("shapes", path) for path in sorted((root / "shapes").glob("*.ttl"))]
    return [
        FileResource(
            uri=AnyUrl(f"{scheme}://{EG_CONNECTOR}/{path.name}"),
            path=path.resolve(),
            name=f"{scheme}://{EG_CONNECTOR}/{path.name}",
            mime_type="text/turtle",
        )
        for scheme, path in entries
    ]


@dataclass(frozen=True)
class InstalledContentRegistration:
    """What :func:`register_installed_content` served."""

    connectors: dict[str, ContentRegistration]
    core_ontology_resources: int
    #: Why a connector serves no seed, by its name; a served seed has no entry.
    seed_failures: dict[str, str] = field(default_factory=dict)


def _seed_failure(mcp: Any, connector: str) -> dict[str, str]:
    """The reason why the content of ``connector`` serves no seed, or nothing."""
    reason = finish_seed(mcp)
    if reason is None:
        return {}
    logger.error("%s serves no seed: %s", connector, reason)
    return {connector: reason}


class InstalledContentError(RuntimeError):
    """The content of one installed package cannot be read; ``connector`` names it."""

    code = "CONTENT_PACKAGE_UNREADABLE"

    def __init__(self, connector: str) -> None:
        self.connector = connector
        super().__init__(f"{self.code}: {connector}")


def _registered(mcp: Any, content: ConnectorContent) -> ContentRegistration:
    try:
        return register_connector_content(mcp, content)
    except Exception as fault:
        raise InstalledContentError(content.connector) from fault


def register_installed_content(
    mcp: Any, providers: tuple[ContentProvider, ...] | None = None
) -> InstalledContentRegistration:
    """Serve every installed package's content and the engine core ontology.

    Duplicate skill identities across packages are reported by name when the
    skill catalog is built (``arbora.core.providers``). A seed that cannot be built
    stops nothing: the log and ``seed_failures`` name the connector and the reason, and
    no pack is built from that content (ARBORA-HOST-R001.10).

    Raises:
        InstalledContentError: a package holds content that cannot be read.
    """
    logging.getLogger(_SKILL_NOTES).setLevel(logging.WARNING)
    registered: dict[str, ContentRegistration] = {}
    failures: dict[str, str] = {}
    for provider in providers if providers is not None else content_providers():
        content = provider()
        registered[content.connector] = _registered(mcp, content)
        # A server holds the seed of one content, so each is finished on its own.
        failures |= _seed_failure(mcp, content.connector)
    core = eg_core_ontology_resources()
    for resource in core:
        mcp.add_resource(resource)
    return InstalledContentRegistration(registered, len(core), failures)


__all__ = [
    "ContentProvider",
    "InstalledContentError",
    "InstalledContentRegistration",
    "content_providers",
    "eg_core_ontology_resources",
    "register_installed_content",
]
