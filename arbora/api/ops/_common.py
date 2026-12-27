"""Shared scaffolding for the tenant-scoped hosted-ops read/write modules.

Factors out the request-params base class, the frozen tenant-state base
class, the "fail closed when a typed port is not composed" refusal, and the
single-port read-op OpSpec/handler pairing duplicated across
:mod:`arbora.api.ops.policy`, `.telemetry`, `.usage`, `.security`,
`.swarm`, `.memory`, `.ops`, `.agents`, and `.work` -- each of which binds
one or more typed ports to a tenant-scoped operation through the
ingest-runner facade convention (see :mod:`arbora.api.ops.ingest`).
Behavior is unchanged: a module imports these instead of repeating them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, create_model

from arbora.api.domain.fleet.fleet_tool_call import capability_providers
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    FreeInRun,
    HttpShape,
    Idempotency,
    OpSpec,
    OwnThing,
    PrincipalRule,
    Surface,
    Verb,
)
from arbora.core.capability_binding import Binding


class Params(BaseModel):
    """Base params model every ops module's request/result types extend."""

    model_config = ConfigDict(extra="forbid")


class FrozenState(BaseModel):
    """Base model for a frozen, closed, read-only state/snapshot payload."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class TenantState(FrozenState):
    """Base model for a frozen, tenant-scoped state/snapshot payload.

    Every single-port reader's state/snapshot/posture/topology payload (and
    the operational-admin store's report/receipt payloads) is ``tenant``
    plus a caller-owned set of fields, so the ``tenant`` field is minted
    once here instead of each module repeating the same
    ``BaseModel``/``ConfigDict``/``tenant`` header.
    """

    tenant: str


def read_op_models(name: str) -> tuple[type[Params], type[Params]]:
    """A ``({name}Params, {name}Result)`` pair for one tenant-scoped read op.

    Every single-port reader module (``policy``, ``telemetry``, ``usage``,
    ``security``, ``swarm``) takes no request fields and returns the same
    ``{"value": dict[str, Any]}`` shape, so the pair is minted here instead
    of each module repeating an identical two-class block.
    """
    params = create_model(f"{name}Params", __base__=Params)
    result = create_model(f"{name}Result", __base__=Params, value=(dict[str, Any], ...))
    return params, result


def bound_service(context: Any, name: str, *, reason: str) -> Any:
    """Return the named composed service, or fail closed with UNAVAILABLE."""
    service = context.services.get(name)
    if service is None:
        raise OperationRefused("UNAVAILABLE", {"reason": reason})
    return service


def _build_op(
    *,
    op_id: str,
    summary: str,
    examples: tuple[str, ...],
    params: type[BaseModel],
    result: type[BaseModel],
    handler: str,
    scope: str,
    verb: Verb,
    effect: Effect,
    idempotency: Idempotency = Idempotency.NONE,
    audit: AuditClass = AuditClass.NONE,
    principals: PrincipalRule = PrincipalRule.ANY,
    confirm: Confirm | None = None,
    surfaces: frozenset[Surface] = frozenset({Surface.MCP, Surface.HTTP, Surface.A2A}),
    http: HttpShape | None = None,
    tags: frozenset[str] = frozenset(),
    envelope: tuple[str, ...] = (),
    engine_rights: tuple[str, ...] = (),
    free_in_run: FreeInRun | None = None,
    only_a_person: bool = False,
    own_thing: OwnThing | None = None,
    stays_inside: bool = False,
) -> OpSpec:
    """The one OpSpec constructor every builder below specializes.

    ``engine_rights`` are what the engine checks besides ``scope``; with them
    declared, nobody is offered an operation that the engine then refuses.
    """
    return OpSpec(
        id=op_id,
        verb=verb,
        summary=summary,
        examples=examples,
        params=params,
        result=result,
        binding=Composite(handler=handler),
        scopes=frozenset({scope, *engine_rights}),
        effect=effect,
        idempotency=idempotency,
        audit=audit,
        principals=principals,
        confirm=confirm,
        surfaces=surfaces,
        http=http,
        tags=tags,
        envelope=envelope,
        free_in_run=free_in_run,
        only_a_person=only_a_person,
        own_thing=own_thing,
        stays_inside=stays_inside,
    )


def build_read_op(*, verb: Verb = Verb.ASK, **kwargs: Any) -> OpSpec:
    """The no-idempotency READ OpSpec shared by every tenant-scoped reader."""
    return _build_op(verb=verb, effect=Effect.READ, **kwargs)


# Retained for the single-reader modules that also use ``handle_tenant_read``.
build_tenant_read_op = build_read_op


def _admin_authority(effect: Effect) -> dict[str, Any]:
    """Admin effects need an undelegated human and the console step-up surface."""
    if effect is not Effect.ADMIN:
        return {}
    return {
        "principals": PrincipalRule.HUMAN_UNDELEGATED,
        "surfaces": frozenset(
            {Surface.MCP, Surface.HTTP, Surface.A2A, Surface.CONSOLE}
        ),
    }


def build_write_op(
    *, verb: Verb = Verb.ACT, effect: Effect = Effect.WRITE, **kwargs: Any
) -> OpSpec:
    """The idempotency-required WRITE OpSpec shared by the store-backed writers."""
    return _build_op(
        verb=verb,
        effect=effect,
        **_admin_authority(effect),
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.EVENT,
        **kwargs,
    )


def require_sources_block(reply: Any) -> Any:
    """Return a source-authority ``reply`` only when it carries the engine's block.

    The block is the unaltered ``audit`` field of the ``SourceCoverage`` reply
    (ARBORA-FLEET-R052.3). It is never dropped to fit a budget and never
    rebuilt here; an absent or empty block refuses ``SOURCES_BLOCK_MISSING``.
    """
    block = reply.get("audit") if isinstance(reply, Mapping) else None
    if not block:
        raise OperationRefused("SOURCES_BLOCK_MISSING", {"field": "audit"})
    return reply


async def handle_tenant_read(
    context: Any, *, service_name: str, unavailable_reason: str
) -> dict[str, Any]:
    """Return one tenant-scoped reader's state, shaped for the OpSpec result."""
    reader = bound_service(context, service_name, reason=unavailable_reason)
    state = await reader.read(tenant=context.caller.tenant)
    return {"value": state.model_dump(mode="json")}


__all__ = [
    "FrozenState",
    "Params",
    "TenantState",
    "bound_service",
    "build_read_op",
    "build_tenant_read_op",
    "build_write_op",
    "handle_tenant_read",
    "require_sources_block",
    "read_op_models",
]


@dataclass
class FleetCaller:
    """Calls fleet children through the same authority ``fleet.call`` uses."""

    context: Any

    async def decision(self, server: str, tool: str, arguments: dict[str, Any]) -> Any:
        """The caller-scope-checked effect decision for one fleet tool call."""
        from arbora.api.ops import fleet

        gateway = self.context.services.get("fleet_gateway")
        if gateway is None:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "fleet gateway is not bound"}
            )
        call_op = next(op for op in fleet.operations() if op.id == "fleet.call")
        params = {"server": server, "tool": tool, "arguments": arguments}
        caller = self.context.caller
        decision = await gateway.effect(call_op, params, caller)
        missing = set(decision.required_scopes) - set(caller.effective_scopes)
        if missing:
            raise OperationRefused(
                "SCOPE_DENIED", {"server": server, "missing": sorted(missing)}
            )
        return decision

    async def providers(
        self, capability: str, *, exclude: Sequence[str] = ()
    ) -> list[Binding]:
        """The admitted providers of ``capability``, best first (ARBORA-FLEET-R121)."""
        return await capability_providers(self.context, capability, exclude=exclude)

    async def call_capability(
        self,
        capability: str,
        arguments: Mapping[str, Any],
        *,
        read_only: bool,
        exclude: Sequence[str] = (),
    ) -> tuple[Binding, Any]:
        """Call the best provider of ``capability``; its binding comes back with the result."""
        binding = (await self.providers(capability, exclude=exclude))[0]
        return binding, await self.call(
            binding.server,
            binding.tool,
            binding.call_arguments(arguments),
            read_only=read_only,
        )

    async def call(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        *,
        read_only: bool,
    ) -> Any:
        """One call through the whole check of ``fleet.call`` (ARBORA-OPS-R918.30)."""
        from arbora.api.ops.nested_invoke import call_connector

        return await call_connector(
            self.context, server, tool, arguments, read_only=read_only
        )
