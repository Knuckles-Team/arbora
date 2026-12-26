"""The six served build-slot lease operations (ARBORA-CAPACITY-R754.1, R754.2).

``capacity.lease.request``, ``.start``, ``.renew``, ``.release``, ``.revoke`` and ``.get``
reach the engine's lease family through the ``capacity_leases`` operation port. The holder
is the verified caller: every handler derives the engine owner digest from
``context.caller.principal`` and the tenant from ``context.caller.tenant``, and no params
model has a field that could set or override either. The engine's owner guard refuses a
holder acting on another holder's lease; an engine refusal passes through with its code.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from types import MappingProxyType
from typing import Any

from arbora.api.contracts.capacity_lease import (
    LeaseFenceParams,
    LeaseGetParams,
    LeaseRequestParams,
    LeaseResult,
    LeaseRevokeParams,
    LeaseStatusResult,
)
from arbora.api.contracts.provisioning import opaque_principal
from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import build_read_op, build_write_op
from arbora.api.ops.ports import port_of
from arbora.api.registry import Confirm, Effect, OpSpec, PrincipalRule, Surface

#: A right of a service alone: the four steps of a worker that holds a slot.
HOLDER_SCOPE = "capacity:lease"
#: The holder reads its own lease; :data:`ANY_LEASE_SCOPE` reads every lease of the tenant.
READ_SCOPE = "work:read"
ANY_LEASE_SCOPE = "ops:read"
ADMIN_SCOPE = "ops:admin"
#: The engine replays a request, start, renew and release by the request's idempotency key;
#: a repeated revoke is the engine's typed ``TRANSITION_REFUSED`` from a terminal state.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "capacity.lease.request": "medulla:AcquireCapacity",
        "capacity.lease.start": "medulla:StartCapacity",
        "capacity.lease.renew": "medulla:RenewCapacity",
        "capacity.lease.release": "medulla:ReleaseCapacity",
        "capacity.lease.revoke": "medulla:RevokeCapacity",
    }
)
_HANDLER = "arbora.api.ops.capacity_lease.handle_capacity_lease_"


def _holder(context: Any) -> tuple[str, str]:
    """The engine owner digest and tenant of the verified caller; never a parameter."""
    return opaque_principal(str(context.caller.principal)), str(context.caller.tenant)


async def handle_capacity_lease_request(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    owner, tenant = _holder(context)
    leases = port_of(context, "capacity_leases")
    async with _of_a_known_cell(context, tenant, params["cell_id"]):
        value = await leases.request(context, owner=owner, tenant=tenant, params=params)
    return {"value": value}


@asynccontextmanager
async def _of_a_known_cell(
    context: Any, tenant: str, cell_id: str
) -> AsyncIterator[None]:
    """A request for a cell that does not exist is ``NOT_FOUND``; the engine names it not."""
    leases = port_of(context, "capacity_leases")
    try:
        yield
    except EngineRefusal as refused:
        known = refused.code != "INTERNAL" or await leases.has_cell(
            context, tenant=tenant, cell_id=cell_id
        )
        if known:
            raise
        raise OperationRefused("NOT_FOUND", {"resource": "cell"}) from None


@asynccontextmanager
async def _of_a_known_lease(context: Any, lease_id: str) -> AsyncIterator[None]:
    """A step on a lease that does not exist is ``NOT_FOUND``; the engine has no name for it."""
    try:
        yield
    except EngineRefusal as refused:
        if refused.code == "INTERNAL":
            await _require_known(context, lease_id)
        raise


async def _require_known(context: Any, lease_id: str) -> None:
    owner, tenant = _holder(context)
    leases = port_of(context, "capacity_leases")
    found = await leases.status(context, tenant=tenant, lease_id=lease_id)
    _require_visible(context, owner, found["lease"])


async def _mutate(
    context: Any, method: str, params: Mapping[str, Any]
) -> dict[str, Any]:
    owner, tenant = _holder(context)
    leases = port_of(context, "capacity_leases")
    async with _of_a_known_lease(context, params["lease_id"]):
        changed = await leases.mutate(
            context, method, owner=owner, tenant=tenant, params=params
        )
    return {"value": changed}


async def handle_capacity_lease_start(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _mutate(context, "StartCapacity", params)


async def handle_capacity_lease_renew(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _mutate(context, "RenewCapacity", params)


async def handle_capacity_lease_release(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _mutate(context, "ReleaseCapacity", params)


async def handle_capacity_lease_revoke(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    from arbora.api.domain.deployment.assembly import require_confirmed_plan

    require_confirmed_plan(op)
    leases = port_of(context, "capacity_leases")
    return {
        "value": await leases.revoke(
            context, tenant=str(context.caller.tenant), params=params
        )
    }


def _require_visible(context: Any, owner: Any, lease: Mapping[str, Any]) -> None:
    """Another holder's lease answers exactly like an absent one."""
    own = lease.get("actor_digest") == owner
    if not own and ANY_LEASE_SCOPE not in context.caller.effective_scopes:
        raise OperationRefused("NOT_FOUND", {"resource": "lease"})


async def handle_capacity_lease_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The holder's own lease, or any lease of the tenant for an administrator."""
    owner, tenant = _holder(context)
    leases = port_of(context, "capacity_leases")
    answer = await leases.status(context, tenant=tenant, lease_id=params["lease_id"])
    _require_visible(context, owner, answer["lease"])
    return {"value": answer}


_SURFACES = frozenset({Surface.MCP, Surface.HTTP, Surface.A2A, Surface.CONSOLE})


def _write(
    name: str, summary: str, example: str, params: Any, scope: str, **kw: Any
) -> OpSpec:
    return build_write_op(
        op_id=f"capacity.lease.{name}",
        summary=summary,
        examples=(example,),
        params=params,
        result=LeaseResult,
        handler=_HANDLER + name,
        scope=scope,
        surfaces=_SURFACES,
        **kw,
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _write(
            "request",
            "Ask for one build slot of a pool",
            "request a build slot in this pool",
            LeaseRequestParams,
            HOLDER_SCOPE,
            confirm=Confirm.NONE,
            principals=PrincipalRule.SERVICE_ONLY,
        ),
        _write(
            "start",
            "Start work on a granted build slot lease",
            "start work on my granted build slot",
            LeaseFenceParams,
            HOLDER_SCOPE,
            confirm=Confirm.NONE,
            principals=PrincipalRule.SERVICE_ONLY,
        ),
        _write(
            "renew",
            "Renew a held build slot lease",
            "renew my build slot lease",
            LeaseFenceParams,
            HOLDER_SCOPE,
            confirm=Confirm.NONE,
            principals=PrincipalRule.SERVICE_ONLY,
        ),
        _write(
            "release",
            "Release a build slot lease",
            "release my build slot",
            LeaseFenceParams,
            HOLDER_SCOPE,
            confirm=Confirm.NONE,
            principals=PrincipalRule.SERVICE_ONLY,
        ),
        _write(
            "revoke",
            "Take a build slot lease back as an administrator",
            "revoke this build slot lease",
            LeaseRevokeParams,
            ADMIN_SCOPE,
            confirm=Confirm.PLAN,
            effect=Effect.DESTRUCTIVE,
            principals=PrincipalRule.HUMAN_UNDELEGATED,
        ),
        build_read_op(
            op_id="capacity.lease.get",
            summary="Show a build slot lease with its newest transitions",
            examples=("show this build slot lease",),
            params=LeaseGetParams,
            result=LeaseStatusResult,
            handler=_HANDLER + "get",
            scope=READ_SCOPE,
            surfaces=_SURFACES,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "handle_capacity_lease_get",
    "handle_capacity_lease_release",
    "handle_capacity_lease_renew",
    "handle_capacity_lease_request",
    "handle_capacity_lease_revoke",
    "handle_capacity_lease_start",
    "operations",
    "specs",
]
