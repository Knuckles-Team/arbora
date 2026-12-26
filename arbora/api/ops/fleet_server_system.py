"""An administrator says whose system a server works at (ARBORA-FLEET-R101.58)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import build_write_op
from arbora.api.registry import Confirm, OpSpec, PrincipalRule

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "FleetSetSystemParams",
    "handle_fleet_server_set_system",
    "operations",
]

#: The write is a compare-and-set on the record's revision.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"fleet.server.set_system": "medulla:CompareAndSetNodeFields"}
)


class FleetSetSystemParams(BaseModel):
    """The server and its mark; ``declared`` takes back what a person set."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    system: Literal["own", "outside", "declared"]
    #: The mark as it is now. The plan shows both, and a change in between voids it.
    replaces: Literal["own", "outside", "unknown"]


class FleetSetSystemResult(BaseModel):
    value: dict[str, Any]


async def handle_fleet_server_set_system(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Record the mark; the running server stays as it is."""
    if op.confirm is not Confirm.PLAN:
        raise OperationRefused("CONFIRMATION_REQUIRED")
    service = context.services.get("server_admin")
    if service is None:
        raise OperationRefused("UNAVAILABLE", {"code": "SERVER_REGISTRY_UNAVAILABLE"})
    done = await service.run(context.caller, "set_system", params)
    return {"value": done}


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            op_id="fleet.server.set_system",
            summary="Say whose system a connected server works at: an own one, or an outside "
            "one that a read sends words to. It decides when a person is asked",
            examples=("this connector works at our own system",),
            params=FleetSetSystemParams,
            result=FleetSetSystemResult,
            handler="arbora.api.ops.fleet_server_system.handle_fleet_server_set_system",
            scope="fleet:control",
            confirm=Confirm.PLAN,
            principals=PrincipalRule.HUMAN_UNDELEGATED,
        ),
    )


specs = operations
