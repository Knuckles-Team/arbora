"""The use-case run gate every ``agents.plan_run`` phase request passes (ARBORA-FLEET-R100.1).

A request that carries ``run_id`` names one phase of one use-case run. The gate
is a composition-time port (``usecase_runs``): the owner of the run machine
decides whether the phase may start and records how it ended; the operation
itself runs the plan as it always does.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from arbora.api.invoke.pipeline import OperationRefused

__all__ = [
    "USECASE_RUN_UNAVAILABLE",
    "PhaseApproval",
    "PhaseGate",
    "PhaseRequest",
    "gate_for",
]

USECASE_RUN_UNAVAILABLE = "USECASE_RUN_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class PhaseApproval:
    """One act step of the phase and the plan reference it ran under."""

    step: str
    plan_ref: str
    #: The arguments the approved call was previewed with (they bind the lease).
    arguments: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PhaseRequest:
    """The run fields of one ``agents.plan_run`` request."""

    run_id: str
    case_id: str
    phase: int
    approvals: Sequence[PhaseApproval] = ()


class PhaseGate(Protocol):
    """The run machine as the operation sees it."""

    async def begin(self, context: Any, request: PhaseRequest) -> None:
        """Admit the phase or refuse it; the refusal names the open approval."""
        ...

    async def settle(self, context: Any, request: PhaseRequest) -> None:
        """Record that the phase's plan ran to completion."""
        ...


def gate_for(context: Any) -> PhaseGate:
    """The composed gate, or a typed refusal when this host serves no use-case runs."""
    gate = context.services.get("usecase_runs")
    if gate is None:
        raise OperationRefused(
            USECASE_RUN_UNAVAILABLE,
            {"reason": "this host serves no use-case runs"},
        )
    return cast(PhaseGate, gate)
