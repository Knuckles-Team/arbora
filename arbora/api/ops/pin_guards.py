"""The served refusals of the medulla pin-lag guards (PIN-LAG: remove after the re-pin).

:mod:`arbora.pin_lag.medulla` names what the pinned engine lacks and raises
``PinLagUnavailable``; this module turns that into the served ``UNAVAILABLE`` refusal. It
sits in ``api`` because the refusal type belongs to the operation layer; ``pin_lag`` stays a
leaf of upstream-shape checks that imports nothing of Arbora.
"""

from __future__ import annotations

from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.pin_lag import medulla as pins
from arbora.pin_lag.unavailable import PinLagUnavailable

__all__ = ["guard_field", "refusal"]


def guard_field(model: str, field: str) -> None:
    """Refuse ``UNAVAILABLE`` naming ``Model.field`` when the pinned shape lacks it."""
    try:
        pins.require_model_field(model, field)
    except PinLagUnavailable as error:
        raise refusal(error) from error


def refusal(error: PinLagUnavailable) -> OperationRefused:
    """The served refusal of a missing capability: ``UNAVAILABLE`` naming it."""
    details: dict[str, Any] = {
        "reason": f"the installed engine does not serve {error.missing}",
        "missing": error.missing,
    }
    return OperationRefused("UNAVAILABLE", details)
