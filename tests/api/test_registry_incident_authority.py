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


def _incident_ops(registry: Any) -> list[Any]:
    """Every incident or anomaly operation that could write: reads served from the
    fleet incident source (ARBORA-OPS-R977) hold no authority and are not listed."""
    return [
        op
        for op in registry
        if ("incident" in op.id.lower() or "anomal" in op.id.lower())
        and (op.effect is not Effect.READ or op.id.startswith("eg."))
    ]


@pytest.mark.spec("ARBORA-OPS-R069")
def test_no_local_incident_writer() -> None:
    incident_ops = _incident_ops(get_registry())
    assert incident_ops, "the engine incident methods must be served"
    for op in incident_ops:
        assert op.id.startswith("eg."), f"{op.id} is not an engine binding"
        assert isinstance(op.binding, EgMethod), f"{op.id} has a local handler"
    served = {
        service
        for service in map(_engine_service, incident_ops)
        if service.startswith("Incident")
    }
    assert served == ENGINE_INCIDENT_METHODS
