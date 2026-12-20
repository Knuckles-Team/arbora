"""A capability the installed engine does not serve refuses typed, naming it (PIN-LAG unification)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import engine_calls
from arbora.pin_lag import meristem
from arbora.pin_lag.unavailable import PinLagUnavailable


def test_the_meristem_guard_raises_the_one_refusal_type() -> None:
    assert meristem.PinLagUnavailable is PinLagUnavailable


async def test_a_method_the_engine_does_not_serve_refuses_unavailable_naming_it() -> (
    None
):
    with pytest.raises(OperationRefused) as refused:
        await engine_calls.engine_send(object(), "NoSuchMethodAnywhere", {})
    assert refused.value.code == "UNAVAILABLE"
    assert "NoSuchMethodAnywhere" in str(refused.value.details)
