"""The capability and arguments of a call that rolls back or scales one workload.

The plan of ``fleet.deploy_watch.dispatch`` and ``fleet.reconcile.run`` names this call, and
the ports in ``arbora/fleet/scaling/fleet_actuator.py`` send it (ARBORA-FLEET-R024.2).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

from arbora.api.domain.fleet.scale_records import (
    ScaleActuationRequest,
    ScaleIntentRecord,
)

__all__ = ["RUNTIMES", "rollback_call", "scale_call", "split_workload"]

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


def scale_call(
    request: ScaleActuationRequest | ScaleIntentRecord,
) -> tuple[str, dict[str, Any]]:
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
