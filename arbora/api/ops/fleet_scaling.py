"""Reconcile and scale-evaluate operations (ARBORA-FLEET-R024.2).

``fleet.reconcile.run`` drives one scale intent through the durable
``ScaleIntentReconciler``; ``fleet.scale.evaluate`` validates a proposed intent against
the scaling authority. Both run behind the registry chokepoint, so caller verification,
the policy filter and audit apply. The rules move unchanged: this module adds no
threshold. The scheduled tick calls ``fleet.reconcile.run`` through ``invoke`` as the
service actor.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

#: The first lease epoch; the declared example uses it for the epoch and its fence.
_FIRST_EPOCH = 1

from arbora.api.domain.fleet.scale_records import (
    ScaleIntentConflict,
    ScaleIntentRecord,
    ScaleLeaseLost,
    ScaleLeaseUnavailable,
)
from arbora.api.domain.fleet.scaling.inventory_writer import set_inventory
from arbora.api.domain.fleet.scaling.scaling_authority import (
    ControllerRegistration,
    FailureDomain,
    ResourcePool,
    ScaleIntent,
    ScaleUnit,
    WorkloadClass,
    validate_scale_intent,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.request_binding import bind_request
from arbora.api.ops._common import bound_service, build_write_op
from arbora.api.registry import Composite, Confirm, Effect, OpSpec, Verb

#: The replay owner of the write: the durable ledger keys an execution by its execution key.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "fleet.reconcile.run": (
            "arbora.fleet.scaling.scaling_intent_reconciler:ScaleIntentLedger"
        ),
        # Every node write is keyed by the request key and the node, so the engine replays it.
        "fleet.scale.inventory.set": "medulla:AddNode",
    }
)

SCOPE = "mcp:delegate"
#: The operator scope that states the scaling inventory.
ADMIN_SCOPE = "mcp:admin"


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FleetReconcileRunParams(_Params):
    intent: ScaleIntentRecord
    controller_id: str = Field(min_length=1, max_length=256)
    dry_run: bool = False


class FleetReconcileRunResult(BaseModel):
    value: dict[str, Any]


class FleetScaleEvaluateParams(_Params):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "intent": {
                        "intent_id": "example",
                        "unit_id": "example",
                        "revision": 1,
                        "expected_unit_revision": 1,
                        "cadence": "shard_placement",
                        "desired_replicas": 0,
                        "signal_summary_ref": {
                            "summary_id": "example",
                            "summary_digest": "0000000000000000000000000000000000000000000000000000000000000000",
                            "source": "prometheus",
                            "unit_id": "example",
                            "signal": "example",
                            "aggregation": "last",
                            "window_start": "2026-01-01T00:00:00Z",
                            "window_end": "2026-01-01T00:01:00Z",
                            "sample_count": 1,
                        },
                        "controller_mode": "native",
                        "proposer_id": "example",
                        "replica_writer_id": "example",
                        "lease_fence": {
                            "lease_id": "example",
                            "lease_epoch": _FIRST_EPOCH,
                            "fence_token": _FIRST_EPOCH,
                            "expires_at": "2026-01-01T00:00:00Z",
                        },
                        "idempotency_key": "example",
                        "reason": "example",
                        "created_at": "2026-01-01T00:00:00Z",
                    }
                }
            ]
        }
    )
    intent: ScaleIntent


class FleetScaleEvaluateResult(BaseModel):
    admitted: bool
    detail: str


class FleetScaleInventorySetParams(_Params):
    #: The revision the operator read; ``0`` before any inventory exists.
    base_revision: int = Field(ge=0)
    failure_domains: tuple[FailureDomain, ...] = ()
    pools: tuple[ResourcePool, ...] = ()
    workloads: tuple[WorkloadClass, ...] = ()
    units: tuple[ScaleUnit, ...] = ()
    controllers: tuple[ControllerRegistration, ...] = ()


class FleetScaleInventorySetResult(BaseModel):
    value: dict[str, int]


def _require_scope(context: Any, scope: str = SCOPE) -> None:
    scopes = getattr(context.caller, "effective_scopes", None) or ()
    if scope not in scopes:
        raise OperationRefused("FLEET_SCOPE_REQUIRED", {"scope": scope})


def _model(value: Any, model: type[BaseModel]) -> Any:
    return value if isinstance(value, model) else model.model_validate(value)


async def handle_fleet_reconcile_run(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Reconcile one durable scale intent; a stale lease refuses ``FLEET_LEASE_FENCED``."""
    del op
    _require_scope(context)
    reconciler = bound_service(
        context, "scale_reconciler", reason="the scale reconciler is not composed"
    )
    intent = _model(params["intent"], ScaleIntentRecord)
    try:
        with bind_request(context):
            result = await reconciler.reconcile(
                intent,
                controller_id=params["controller_id"],
                dry_run=bool(params.get("dry_run", False)),
            )
    except (ScaleLeaseUnavailable, ScaleLeaseLost, ScaleIntentConflict) as exc:
        raise OperationRefused(
            "FLEET_LEASE_FENCED", {"reason": type(exc).__name__}
        ) from None
    return {"value": result.model_dump(mode="json")}


async def handle_fleet_scale_evaluate(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Validate a proposed intent against the current scaling authority revision."""
    del op
    _require_scope(context)
    source = bound_service(
        context, "scale_authority", reason="the scaling authority is not composed"
    )
    intent = _model(params["intent"], ScaleIntent)
    authority = await source.snapshot(context)
    try:
        validate_scale_intent(intent, authority)
    except ValueError as exc:
        return {"admitted": False, "detail": str(exc)[:512]}
    return {"admitted": True, "detail": "intent admitted by the scaling authority"}


async def handle_fleet_scale_inventory_set(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Set the scaling inventory graph nodes at the next revision (ARBORA-FLEET-R024.17)."""
    from arbora.api.domain.deployment.assembly import require_confirmed_plan

    require_confirmed_plan(op)
    _require_scope(context, ADMIN_SCOPE)
    model = _model(params, FleetScaleInventorySetParams)
    records = {
        name: tuple(getattr(model, name))
        for name in ("failure_domains", "pools", "workloads", "units", "controllers")
    }
    return {"value": await set_inventory(context, model.base_revision, records)}


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            op_id="fleet.reconcile.run",
            summary="Reconcile one durable scale intent through the fenced reconciler",
            examples=("reconcile this scale intent",),
            params=FleetReconcileRunParams,
            result=FleetReconcileRunResult,
            handler="arbora.api.ops.fleet_scaling.handle_fleet_reconcile_run",
            scope=SCOPE,
        ),
        build_write_op(
            op_id="fleet.scale.inventory.set",
            summary="Set the scaling inventory nodes the scale authority is read from",
            examples=("set the scale inventory",),
            params=FleetScaleInventorySetParams,
            result=FleetScaleInventorySetResult,
            handler="arbora.api.ops.fleet_scaling.handle_fleet_scale_inventory_set",
            scope=ADMIN_SCOPE,
            confirm=Confirm.PLAN,
        ),
        OpSpec(
            id="fleet.scale.evaluate",
            verb=Verb.ASK,
            summary="Evaluate a proposed scale intent against the scaling authority",
            examples=("would this scale intent be admitted",),
            params=FleetScaleEvaluateParams,
            result=FleetScaleEvaluateResult,
            binding=Composite(
                handler="arbora.api.ops.fleet_scaling.handle_fleet_scale_evaluate"
            ),
            scopes=frozenset({SCOPE}),
            effect=Effect.READ,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "FleetReconcileRunParams",
    "FleetScaleEvaluateParams",
    "FleetScaleInventorySetParams",
    "handle_fleet_reconcile_run",
    "handle_fleet_scale_inventory_set",
    "handle_fleet_scale_evaluate",
    "operations",
    "specs",
]
