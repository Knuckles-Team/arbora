"""Session open writes one record (ARBORA-IDENTITY-R026.2)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.identity.client_session import ClientSessionRefused, record_session_open
from arbora.mcp_server.backing.middlewares import ActorContextMiddleware
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.key_cache import JwksCache
from tests.identity._session_fakes import Engine


def _actor() -> ActorContext:
    return ActorContext(
        actor_id="person:ada",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )


@pytest.mark.spec("ARBORA-IDENTITY-R026.2")
def test_open_stores_one_record_per_session() -> None:
    engine = Engine()
    for _ in range(2):  # a repeated initialize writes nothing new
        asyncio.run(record_session_open(_actor(), session_id="s1", engine=engine))
    assert list(engine.nodes) == ["client_session:tenant:one:s1"]
    assert engine.nodes["client_session:tenant:one:s1"]["label"] == "ClientSession"
    with pytest.raises(ClientSessionRefused):
        asyncio.run(
            record_session_open(
                ActorContext(actor_id="x", tenant_id="t", used_by=SessionUse.REQUEST),
                session_id="s2",
                engine=engine,
            )
        )
    assert len(engine.nodes) == 1
    # The MCP initialize hook of the served server is the caller of the write.
    assert callable(
        ActorContextMiddleware(
            keys=JwksCache(RuntimeConfig()), require_verified_session=True
        ).on_initialize
    )


class _SessionEngine:
    """Records the session and actor that are ambient when the node is written."""

    def __init__(self) -> None:
        self.seen: list[tuple[object, object]] = []

    def create_client_session(
        self, node_id: str, label: str, properties: object
    ) -> bool:
        from arbora.security.actor_context import current_actor
        from arbora.security.session import current_session

        self.seen.append((current_session(), current_actor()))
        return True


@pytest.mark.spec("ARBORA-IDENTITY-R026.2")
def test_initialize_writes_the_session_node_as_the_verified_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The node write at initialize runs under the caller's own minted session.

    No session is ambient at initialize, so the engine refused the write with
    ``SessionRequiredError`` and every authenticated initialize logged an ERROR.
    """
    from arbora.security import request_identity
    from arbora.security.actor_context import IdentityRequiredError, current_actor
    from arbora.security.session import current_session

    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "policy:fixture")

    actor = ActorContext(
        actor_id="person:ada",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        roles=("kg:read",),
        credential_expires_at=int(time.time()) + 3600,
        used_by=SessionUse.REQUEST,
    )
    monkeypatch.setattr(request_identity, "actor_from_claims", lambda *_: actor)
    engine = _SessionEngine()
    middleware = ActorContextMiddleware(
        keys=JwksCache(RuntimeConfig()),
        require_verified_session=True,
        engine_provider=lambda: engine,
    )
    monkeypatch.setattr(middleware, "_claims", lambda _context: {"sub": "ada"})

    async def initialize(_context: object) -> str:
        return "initialized"

    from types import SimpleNamespace

    context: Any = SimpleNamespace(fastmcp_context=SimpleNamespace(session_id="s9"))

    async def run() -> str:
        return await middleware.on_initialize(context, initialize)

    assert asyncio.run(run()) == "initialized"
    ((session, seen_actor),) = engine.seen
    assert session is not None
    assert seen_actor is actor
    assert current_session() is None
    with pytest.raises(IdentityRequiredError):
        current_actor()
