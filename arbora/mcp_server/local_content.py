"""A local install provisions arbora's own content at its first start.

The mode without sign-in is one computer with no operator step. The content is
judged from the store, so an interrupted first start is carried on by the next one
and a later process finds it ready.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from arbora.api.contracts import pack_import_authority
from arbora.security import anonymous
from arbora.semantic_content import (
    SemanticContentNotReadyError,
    required_content_connectors,
    verify_semantic_content,
)
from arbora.semantic_provisioning import bind_session_graph, provision_semantic_content

logger = logging.getLogger(__name__)

__all__ = ["provision_local_content"]


async def _content_ready(engine: Any, session: Any) -> bool:
    graph = str(session.graph)
    try:
        with bind_session_graph(graph):
            await verify_semantic_content(
                client=engine.graph_compute.for_graph(graph).async_client,
                tenant_id=str(anonymous.session_context(session)["tenant"]),
                graph=graph,
                connectors=required_content_connectors(),
            )
    except SemanticContentNotReadyError:
        return False
    return True


async def provision_local_content(
    *, engine: Any, session: Any, action_policies: Any, served_url: str
) -> bool:
    """Provision in mode none when the store lacks the content; ``True`` if it did."""
    if not anonymous.enabled() or await _content_ready(engine, session):
        return False
    logger.warning("First start on this computer: importing arbora's own content")
    started = time.monotonic()
    await provision_semantic_content(
        engine=engine,
        session=session,
        served_url=served_url,
        action_policies=action_policies,
        pack_import_authority=pack_import_authority,
    )
    logger.warning("Own content imported in %.0f s", time.monotonic() - started)
    return True
