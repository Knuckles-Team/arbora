"""Arbora holds no local incident authority (ARBORA-OPS-R069)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, EgMethod

#: The engine methods that own incident and health-anomaly state.
ENGINE_INCIDENT_METHODS = frozenset(
    {
        "IncidentRecordAnomaly",
        "IncidentCorrelate",
        "IncidentEvidence",
        "IncidentRelatedClaims",
        "IncidentSetStatus",
    }
)


def _engine_service(op: Any) -> str:
    """The engine service an operation is bound to; the caller asserts it is an engine binding."""
    assert isinstance(op.binding, EgMethod)
    return op.binding.service


@pytest.mark.spec("ARBORA-OPS-R069")
def test_no_local_incident_writer() -> None:
    """No local incident writer; ARBORA-OPS-R977 adds the one local incident read.

    ``incidents.list`` only projects the incident list a connector declares and
    holds no incident state, so it is the single non-engine incident operation.
    """
    registry = get_registry()
    incident_ops = [
        op
        for op in registry
        if "incident" in op.id.lower() or "anomal" in op.id.lower()
    ]
    assert incident_ops, "the engine incident methods must be served"
    # A local read projects a connector's own incident list (ARBORA-OPS-R977);
    # it holds no state. Every other incident operation is an engine binding.
    local_reads = [
        op
        for op in incident_ops
        if op.effect is Effect.READ and not op.id.startswith("eg.")
    ]
    assert [op.id for op in local_reads] == ["incidents.list"]
    incident_ops = [op for op in incident_ops if op not in local_reads]
    for op in incident_ops:
        assert op.id.startswith("eg."), f"{op.id} is not an engine binding"
        assert isinstance(op.binding, EgMethod), f"{op.id} has a local handler"
    served = {
        service
        for service in map(_engine_service, incident_ops)
        if service.startswith("Incident")
    }
    assert served == ENGINE_INCIDENT_METHODS
