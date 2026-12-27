"""The served A2A door over the real path of the operations, for one signed-in caller."""

from __future__ import annotations

import json
from dataclasses import replace
from functools import partial
from typing import Any

from fastapi import FastAPI

from arbora.a2a.application import _Door
from arbora.a2a.mcp import register_a2a_routes
from arbora.api.http.auth import HTTPAuthenticationError
from arbora.api.invoke.executor import BoundOperationRuntime
from arbora.api.invoke.raised_refusals import OperationRefused, settled_refusal
from arbora.api.ops import a2a_door, agents
from arbora.api.registry import Registry
from arbora.core.settings import RuntimeConfig
from arbora.security.key_cache import JwksCache
from arbora.security.operation_result import OpError
from tests.a2a._admitted import admitted_in
from tests.api._support import make_verified_caller
from tests.api.test_invoke_contract import FixtureRuntime, setup_services

SCOPES = frozenset({"kg:read", "kg:write", "work:write"})
HEADERS = {"Authorization": "Bearer verified", "Idempotency-Key": "send-key"}


class DoorRuntime(FixtureRuntime):
    """The fixture identity runtime with the production dispatch of the operations."""

    def __init__(self, a2a: Any) -> None:
        super().__init__()
        self.bindings = {"a2a": a2a}

    async def dispatch(self, op: Any, params: Any, context: Any) -> Any:
        host: Any = self
        return await BoundOperationRuntime.dispatch(host, op, params, context)


class SignedIn:
    """One verified caller for the one accepted token."""

    def __init__(self, scopes: frozenset[str] = SCOPES, session: Any = None) -> None:
        caller = make_verified_caller("kg:read")(effective_scopes=scopes)
        named = replace(caller.session.actor, session_ref="session:one")
        opened = session or replace(caller.session, actor=named)
        self.caller = replace(caller, session=opened)

    async def authenticate(self, request: Any) -> Any:
        if request.headers.get("Authorization") != "Bearer verified":
            raise HTTPAuthenticationError("no verified identity", 401)
        return self.caller


def door_services(service: Any) -> tuple[Any, Any]:
    """The path of the operations for ``service``, and the record of its audit."""
    services, _runtime, audit, *_ = setup_services(
        registry=Registry([*agents.operations(), *a2a_door.operations()]),
        runtime=DoorRuntime(service),
        external_effect_operations=frozenset({"agents.tasks.cancel"}),
    )
    return services, audit


class _Routes:
    """An application that takes routes as the served MCP one does."""

    def __init__(self) -> None:
        self.app = FastAPI()

    def custom_route(self, path: str, methods: list[str]) -> Any:
        return partial(self.app.add_api_route, path, methods=methods)


def a2a_application(**parts: Any) -> FastAPI:
    """The served routes of A2A, alone in an application."""
    routes = _Routes()
    register_a2a_routes(routes, **parts)
    return routes.app


def door(service: Any, who: Any = None) -> FastAPI:
    authenticator: Any = who or SignedIn()
    return a2a_application(
        service=service,
        operation_services=door_services(service)[0],
        operation_authenticator=authenticator,
    )


class BearerSignedIn:
    """The caller whom the bearer token names, as the identity layer of arbora reads it."""

    async def authenticate(self, request: Any) -> Any:
        from arbora.security import request_identity

        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        actor = await request_identity.actor_from_bearer_token(
            token, keys=JwksCache(RuntimeConfig())
        )
        made = make_verified_caller("kg:read")(
            principal=actor.actor_id,
            tenant=actor.tenant_id,
            effective_scopes=frozenset({*actor.roles, "work:write"}),
        )
        named = replace(actor, session_ref=actor.session_ref or "session:one")
        return replace(made, session=replace(made.session, actor=named))


def host_door(host: Any = None) -> FastAPI:
    """The door over the real run service of a composed host."""
    from arbora.mcp_server import host_context

    service = (host or host_context.build_host_context()).runs.a2a
    # The test host has no process identity that could read the record at the engine.
    authority: Any = service.authority
    authority.standing_reader = admitted_in("tenant:one")
    return door(service, BearerSignedIn())


def answer_of(error: BaseException) -> Any:
    """What a caller of the door reads when the run service raised ``error``."""
    nothing: Any = None
    refused = settled_refusal(error) or OpError("INTERNAL")
    if isinstance(error, OperationRefused):
        refused = OpError(error.code, error.details)
    return _Door(nothing, door_services(None)[0], nothing)._refused(
        "1", refused, "agents.run"
    )


def refusal_of(response: Any) -> dict[str, Any]:
    """The refusal that every door gives, out of an answer of the protocol."""
    body = response.json() if hasattr(response, "json") else json.loads(response.body)
    refused: dict[str, Any] = body["error"]["data"]["error"]
    return refused


__all__ = [
    "HEADERS",
    "BearerSignedIn",
    "SCOPES",
    "DoorRuntime",
    "SignedIn",
    "answer_of",
    "door",
    "door_services",
    "host_door",
    "refusal_of",
]
