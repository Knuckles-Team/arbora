"""Import arbora's own packs when the store lacks them (ARBORA-FLEET-R078).

The verified catalog is composed only on arbora's own current packs. An empty store has
none, and an engine cannot read the ones that an older engine wrote. A start imports
them itself, off the serving path, so no deployment step has to run first.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from arbora.semantic_content import (
    ContentProvider,
    default_content_providers,
    read_pack_status,
)

logger = logging.getLogger(__name__)

__all__ = ["import_missing_own_packs", "own_served_url"]


def own_served_url(host: Any, port: Any) -> str:
    """Where arbora serves its own MCP surface: the configured URL, else this process.

    An address that listens on every interface is reached over loopback.
    """
    from arbora.fleet.onboarding_service import configured_served_url

    name = str(host or "")
    if name in ("", "0.0.0.0", "::"):  # nosec B104 - compared, never bound
        name = "127.0.0.1"
    elif ":" in name:
        name = f"[{name}]"
    return configured_served_url() or f"http://{name}:{port}/mcp"


async def _missing(engine: Any, session: Any, connectors: Sequence[str]) -> list[str]:
    from medulla.generated.connector_pack import ConnectorPackStatusRequest

    from arbora.security.anonymous import session_context
    from arbora.semantic_provisioning import bind_session_graph

    tenant_id = str(session_context(session)["tenant"])
    graph = str(session.graph)
    client = engine.graph_compute.for_graph(graph).async_client
    found = []
    for connector in connectors:
        request = ConnectorPackStatusRequest(connector=connector, tenant_id=tenant_id)
        with bind_session_graph(graph):
            status = await read_pack_status(client, request, graph)
        if getattr(status, "head", None) is None:
            found.append(connector)
    return found


async def import_missing_own_packs(
    *,
    engine: Any,
    session: Any,
    action_policies: Any,
    served_url: str,
    providers: Sequence[ContentProvider] | None = None,
) -> tuple[str, ...]:
    """Import the own packs that the store lacks; returns their names.

    A failure is raised, so the warm-up tries again. A pack with a head is left alone:
    a new release of it is still the deployment step's work.
    """
    from arbora.api.contracts import pack_import_authority
    from arbora.semantic_provisioning import provision_semantic_content

    chosen = tuple(providers or default_content_providers())
    missing = await _missing(
        engine, session, [provider().connector for provider in chosen]
    )
    if not missing:
        return ()
    logger.info("importing arbora's own packs: %s", ", ".join(missing))
    await provision_semantic_content(
        engine=engine,
        session=session,
        served_url=served_url,
        action_policies=action_policies,
        pack_import_authority=pack_import_authority,
        providers=chosen,
    )
    return tuple(missing)
