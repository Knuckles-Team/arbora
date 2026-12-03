"""Release-gate events through the explicit machine (ARBORA-OPS-R960.4)."""

from __future__ import annotations

from typing import Any

from arbora.observer.emit import emit
from arbora.observer.machines import GateEvent, ReleaseGateMachine


def emit_gate(
    context: Any, machine: ReleaseGateMachine, gate: str, target: str
) -> None:
    """One ``release_gate`` event for the machine's state, tenant from the caller."""
    tenant = getattr(getattr(context, "caller", None), "tenant", None)
    if not tenant:  # an unverified context has no tenant to observe for
        return
    emit(
        "release_gate",
        subject=f"urn:arbora:release-gate:{gate}",
        state=machine.state.value.lower(),
        attrs={"gate": gate, "target": target[:256]},
        tenant=str(tenant),
    )


def start_gate(context: Any, gate: str, target: str) -> ReleaseGateMachine:
    """Start a gate: ``Pending`` to ``Running``, and say so."""
    machine = ReleaseGateMachine()
    machine.apply(GateEvent.START)
    emit_gate(context, machine, gate, target)
    return machine


def finish_gate(
    context: Any, machine: ReleaseGateMachine, gate: str, target: str, event: GateEvent
) -> None:
    """Apply the closing event (pass, fail or waive) and say so."""
    machine.apply(event)
    emit_gate(context, machine, gate, target)


__all__ = ["emit_gate", "finish_gate", "start_gate"]
