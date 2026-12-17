"""Provisioning ports that act through the fleet (ARBORA-FLEET-R024.12, R024.13).

The engine makes no connector call, so a scale or a rollback is one governed
``fleet.call`` to the connector that declares the capability (ARBORA-FLEET-R121):
``workload.scale.deployment``, ``workload.scale.statefulset`` or ``workload.rollback``.
The core arguments are ``name``, ``namespace``, ``replicas`` and ``cluster``; the
declaration maps them onto its tool's own. A target names its workload as
``<namespace>/<name>``; the runtime id selects the workload kind. Replica counts are
absolute, so a replay of one execution key converges on the same state.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.api.domain.fleet.fleet_tool_call import call_capability, refused_result
from arbora.api.domain.fleet.scale_records import (
    ScaleActuationRequest,
    ScaleActuationResult,
    ScaleIntentState,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.request_binding import bound_request

ROLLBACK_CAPABILITY = "workload.rollback"

#: The runtime ids an actuation target may carry, and the capability that scales each.
RUNTIMES = MappingProxyType(
    {
        "deployment": "workload.scale.deployment",
        "statefulset": "workload.scale.statefulset",
    }
)


def split_workload(workload_id: str) -> tuple[str, str]:
    """``<namespace>/<name>``; a bare name is in the ``default`` namespace."""
    namespace, _, name = workload_id.rpartition("/")
    return namespace or "default", name


def scale_call(request: ScaleActuationRequest) -> tuple[str, dict[str, Any]]:
    """The capability and core arguments that set one target's replica count."""
    namespace, name = split_workload(request.target.workload_id)
    capability = RUNTIMES.get(request.target.runtime_id)
    if capability is None:
        raise ValueError(f"no scale capability for runtime {request.target.runtime_id}")
    arguments: dict[str, Any] = {
        "name": name,
        "namespace": namespace,
        "replicas": request.desired_replicas,
        "cluster": request.target.cluster_id,
    }
    return capability, arguments


def rollback_call(service: str) -> tuple[str, dict[str, Any]]:
    """The capability and core arguments that undo the last rollout of one service."""
    namespace, name = split_workload(service)
    return ROLLBACK_CAPABILITY, {"name": name, "namespace": namespace}


async def deploy_rollback(context: Any, service: str, detail: str) -> None:
    """Roll one service back through ``fleet.call``; a refusing connector refuses."""
    del detail
    capability, arguments = rollback_call(service)
    _binding, result = await call_capability(context, capability, arguments)
    if refused_result(result):
        raise OperationRefused(
            "UPSTREAM_FAILED", {"reason": "the rollback was refused"}
        )


def _failed(
    request: ScaleActuationRequest, code: str, detail: str, *, retryable: bool
) -> ScaleActuationResult:
    return ScaleActuationResult(
        execution_key=request.execution_key,
        target=request.target,
        state=ScaleIntentState.FAILED,
        scaled=False,
        retryable=retryable,
        error_code=code,
        detail=detail,
    )


def _observed_replicas(result: Any, desired: int) -> int | None:
    """The replica count the connector reports, or ``None`` when it reports none."""
    if isinstance(result, Mapping):
        for key in ("replicas", "spec_replicas", "observed_replicas"):
            value = result.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
    return None


class FleetScaleActuator:
    """Apply one typed scale request through the fleet; replays converge on one count."""

    name = "fleet-container-manager"

    def __init__(
        self,
        dispatch: Callable[[str, Mapping[str, Any]], Any] | None = None,
    ) -> None:
        self._dispatch = dispatch or _dispatch_on_request_loop

    def apply(self, request: ScaleActuationRequest) -> ScaleActuationResult:
        if request.dry_run:
            return ScaleActuationResult(
                execution_key=request.execution_key,
                target=request.target,
                state=ScaleIntentState.SIMULATED,
                scaled=False,
                detail="dry run: no connector call was made",
            )
        try:
            capability, arguments = scale_call(request)
        except ValueError as exc:
            return _failed(request, "unsupported_runtime", str(exc), retryable=False)
        try:
            result = self._dispatch(capability, arguments)
        except OperationRefused as exc:
            return _failed(
                request, exc.code.lower(), "the fleet refused", retryable=False
            )
        except Exception as exc:
            logging.getLogger(__name__).debug(
                "an unreachable connector is retryable", exc_info=True
            )
            return _failed(
                request, "fleet_call_failed", type(exc).__name__, retryable=True
            )
        if refused_result(result):
            return _failed(request, "connector_refused", "refused", retryable=False)
        observed = _observed_replicas(result, request.desired_replicas)
        if observed is None:
            return _failed(
                request, "replicas_not_reported", "no replica count", retryable=True
            )
        return ScaleActuationResult(
            execution_key=request.execution_key,
            target=request.target,
            state=ScaleIntentState.SUCCEEDED,
            scaled=True,
            observed_replicas=observed,
            detail="scaled through the fleet",
        )


def _dispatch_on_request_loop(capability: str, arguments: Mapping[str, Any]) -> Any:
    """Run one capability call on the loop of the request that started this reconcile."""
    context, loop = bound_request()
    future = asyncio.run_coroutine_threadsafe(
        call_capability(context, capability, arguments), loop
    )
    return future.result()[1]
