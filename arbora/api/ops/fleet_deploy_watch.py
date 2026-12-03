"""Deploy-watch verdict operation (ARBORA-FLEET-R024.1).

Arbora-owned typed operation reproducing the deploy-watch verdict decision
that previously sat beside the agent runner in meristem's
``orchestration/`` package (ARBORA-FLEET-R024). It runs behind the same
caller verification and policy filter as every other fleet operation: the
registry's :func:`arbora.api.registry.authorized` chokepoint enforces the
declared ``scopes`` and the served policy decision before this handler is
ever reached, exactly as it does for :mod:`arbora.api.ops.fleet`.

The durable watch-scheduling, observer-polling and rollback-dispatch pieces
of the original module (``watch_deploy``/``run_deploy_watch``/
``default_on_fail``) are Arbora service-skeleton work for the sibling
reconciler/autoscaler/scaling-authority behaviors tracked under
ARBORA-FLEET-R024.2; this operation covers the verdict rule only.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.domain.control_plane.fleet_watch.service import (
    DeployProbe,
    evaluate_deploy_watch,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import bound_service, build_write_op
from arbora.api.registry import Composite, Effect, OpSpec, Verb
from arbora.observer.gates import finish_gate, start_gate
from arbora.observer.machines import GateEvent


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FleetDeployWatchEvaluateParams(_Params):
    service: str = Field(min_length=1, max_length=256)
    probes: tuple[DeployProbe, ...] = ()


#: The rollback is one ``fleet.call`` the durable effect journal settles at most once.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "fleet.deploy_watch.dispatch": "arbora.api.domain.mcp_server.effect_journal:EgEffectJournal",
    }
)


class FleetDeployWatchDispatchResult(BaseModel):
    outcome: str
    dispatched: bool
    detail: str


class FleetDeployWatchResult(BaseModel):
    outcome: str
    detail: str
    healthy_probes: int
    probes: int


async def handle_fleet_deploy_watch_evaluate(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Compute the deploy-watch verdict for a completed probe sequence."""

    del op  # authorization already ran at the registry chokepoint
    probes = tuple(
        probe if isinstance(probe, DeployProbe) else DeployProbe(**probe)
        for probe in params.get("probes", ())
    )
    gate = start_gate(context, "deploy_watch", params["service"])
    verdict = evaluate_deploy_watch(params["service"], probes)
    # No observation closes the gate as waived: no evidence is neither pass nor fail.
    closing = {
        "success": GateEvent.GATE_PASSED,
        "failed": GateEvent.FAIL,
        "unobserved": GateEvent.WAIVE,
    }[verdict.outcome]
    finish_gate(context, gate, "deploy_watch", params["service"], closing)
    return verdict.model_dump()


async def handle_fleet_deploy_watch_dispatch(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Dispatch the rollback only after a ``failed`` verdict (ARBORA-FLEET-R024.2).

    ``success`` and ``unobserved`` dispatch nothing: no evidence never rolls back.
    """

    verdict = await handle_fleet_deploy_watch_evaluate(context, params, op)
    if verdict["outcome"] != "failed":
        return {**verdict, "dispatched": False}
    rollback = bound_service(
        context, "deploy_rollback", reason="the rollback dispatcher is not composed"
    )
    try:
        await rollback(context, params["service"], verdict["detail"])
    except OperationRefused:
        raise
    return {**verdict, "dispatched": True}


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            op_id="fleet.deploy_watch.dispatch",
            summary="Roll a service back when its deploy-watch verdict is failed",
            examples=("roll back this service if the deploy watch failed",),
            params=FleetDeployWatchEvaluateParams,
            result=FleetDeployWatchDispatchResult,
            handler=(
                "arbora.api.ops.fleet_deploy_watch.handle_fleet_deploy_watch_dispatch"
            ),
            scope="mcp:delegate",
        ),
        OpSpec(
            id="fleet.deploy_watch.evaluate",
            verb=Verb.ASK,
            summary=(
                "Evaluate a deploy-watch probe sequence's "
                "success/failed/unobserved verdict"
            ),
            examples=("did the deploy watch for this service pass",),
            params=FleetDeployWatchEvaluateParams,
            result=FleetDeployWatchResult,
            binding=Composite(
                handler=(
                    "arbora.api.ops.fleet_deploy_watch."
                    "handle_fleet_deploy_watch_evaluate"
                )
            ),
            scopes=frozenset({"mcp:delegate"}),
            effect=Effect.READ,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "FleetDeployWatchDispatchResult",
    "FleetDeployWatchEvaluateParams",
    "FleetDeployWatchResult",
    "handle_fleet_deploy_watch_dispatch",
    "handle_fleet_deploy_watch_evaluate",
    "operations",
    "specs",
]
