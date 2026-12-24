"""The real invoke pipeline behind a handler that calls a connector (ARBORA-OPS-R918.30).

A handler reaches a connector only through ``fleet.call``. A test of such a handler with a
made context therefore needs the pipeline as well: :func:`with_fleet_door` composes it over
the test's own fake gateway, so that rights, confirmation and audit are the real ones.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from arbora.api.invoke.pipeline_services import FleetCallDecision
from arbora.api.registry import Confirm, Executor, PrincipalRule

from ._execution_support import FakeAuditServices, execution_caller, invoke_services


class DecidingGateway:
    """The fake gateway of a test, whose short decision is made a complete one."""

    def __init__(self, gateway: Any) -> None:
        self._gateway = gateway

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gateway, name)

    async def effect(self, op: Any, params: Any, caller: Any) -> FleetCallDecision:
        given = await self._gateway.effect(op, params, caller)
        if isinstance(given, FleetCallDecision):
            return given
        return FleetCallDecision(
            effect=given.effect,
            confirm=getattr(given, "confirm", Confirm.NONE),
            principals=PrincipalRule.ANY,
            executor=Executor.CALLER,
            required_scopes=frozenset(getattr(given, "required_scopes", ())),
            executor_scopes=frozenset(),
            subject_id=None,
            credential_mode="delegated",
        )


def _verified(caller: Any) -> Any:
    """The test's caller as the pipeline accepts one."""
    if not isinstance(caller, SimpleNamespace):
        return caller
    known = execution_caller(
        scopes=frozenset(getattr(caller, "effective_scopes", None) or {"mcp:delegate"})
    )
    named = {
        name: getattr(caller, name)
        for name in ("tenant", "principal", "session")
        if getattr(caller, name, None) is not None
    }
    claims: Mapping[str, Any] = {
        **known.engine_claims,
        **{k: v for k, v in named.items() if k != "session"},
    }
    return replace(known, **named, engine_claims=dict(claims))


def with_fleet_door(context: Any, audit: FakeAuditServices | None = None) -> Any:
    """``context`` with the real pipeline over its own ``fleet_gateway``."""
    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        return context
    if hasattr(gateway, "effect"):
        context.services["fleet_gateway"] = DecidingGateway(gateway)
    context.caller = _verified(context.caller)
    context.operation_services = invoke_services(
        context.services, audit or FakeAuditServices()
    )
    return context
