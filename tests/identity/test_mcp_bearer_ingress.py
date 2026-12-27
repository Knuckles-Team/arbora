"""MCP runs ``verify_bearer`` before the engine authority (ARBORA-IDENTITY-R017.5, MCP half)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.backing.middlewares import ActorContextMiddleware
from arbora.security.bearer import BearerRefusal, BearerRefused
from arbora.security.key_cache import JwksCache
from arbora.security.people import PersonRefused


@pytest.mark.spec("ARBORA-IDENTITY-R017.5")
def test_mcp_tool_call_verifies_the_bearer_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logged: list[str] = []
    monkeypatch.setattr(
        "arbora.mcp_server.backing.middlewares.logger.warning",
        lambda message, *args: logged.append(message % args),
    )
    order: list[str] = []

    async def precheck(token: str, **_):
        order.append("bearer")
        if token == "bad":
            raise BearerRefused(BearerRefusal.SIGNATURE_INVALID)

    monkeypatch.setattr("arbora.security.bearer.precheck_bearer", precheck)
    middleware = ActorContextMiddleware(
        keys=JwksCache(RuntimeConfig()), require_verified_session=True
    )
    claims = {"sub": "person:ada", "tenant_id": "tenant:one", "scope": "kg:read"}
    monkeypatch.setattr(ActorContextMiddleware, "_claims", lambda self, context: claims)

    def _engine_refuses(c: Any, config: Any = None) -> None:
        order.append("engine")
        raise RuntimeError("authority")

    monkeypatch.setattr(
        "arbora.security.request_identity.actor_from_claims", _engine_refuses
    )

    async def next_call(context):
        return "ran"

    for token, expected in (("good", RuntimeError), ("bad", PermissionError)):
        order.clear()
        monkeypatch.setattr(
            ActorContextMiddleware, "_raw_token", staticmethod(lambda t=token: t)
        )
        with pytest.raises(expected):
            asyncio.run(middleware.on_call_tool(SimpleNamespace(), next_call))  # type: ignore[arg-type]
        assert order[0] == "bearer"
        assert ("engine" in order) == (
            token == "good"
        )  # a refused bearer reaches nothing
    # The host's log names the reason of the one refusal, and never the token.
    assert logged == [
        f"Bearer refused at the MCP door: {BearerRefusal.SIGNATURE_INVALID.value}"
    ]


@pytest.mark.spec("ARBORA-IDENTITY-R017.5")
@pytest.mark.parametrize(
    "method",
    ["resources/list", "resources/read", "prompts/get", "prompts/list", "tools/list"],
)
@pytest.mark.parametrize("bad", ["", "token", "person"])
def test_a_list_a_resource_and_a_prompt_need_a_caller_who_may_come_in(
    method: str, bad: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def precheck(_token: str, **_: Any) -> None:
        if bad == "token":
            raise BearerRefused(BearerRefusal.TOO_LONG_LIVED)

    async def named(actor: Any, *_: Any) -> Any:
        if bad == "person":
            raise PersonRefused("PERSON_REFUSED")
        return actor

    monkeypatch.setattr("arbora.security.bearer.precheck_bearer", precheck)
    monkeypatch.setattr("arbora.security.request_identity.named_person", named)
    claims = {"sub": "ada", "tenant_id": "tenant:one", "scope": "kg:read"}
    monkeypatch.setattr(ActorContextMiddleware, "_claims", lambda *_: claims)
    monkeypatch.setattr(
        ActorContextMiddleware, "_raw_token", staticmethod(lambda: "token")
    )
    middleware = ActorContextMiddleware(
        keys=JwksCache(RuntimeConfig()), require_verified_session=True
    )

    async def next_call(_context: Any) -> str:
        return "read"

    asked = middleware.on_request(SimpleNamespace(method=method), next_call)  # type: ignore[arg-type]
    if bad:
        with pytest.raises(PermissionError):
            asyncio.run(asked)
    else:
        assert asyncio.run(asked) == "read"
