"""The order outlet machine and the closed order mode (ARBORA-DATA-MARKET-R007.9)."""

from __future__ import annotations

import itertools

import pytest

from arbora.api.domain.finance import order_outlet as o
from arbora.api.domain.finance.dca import DCAPlan, PlanMode
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import finance

pytestmark = pytest.mark.spec("ARBORA-DATA-MARKET-R007.9")

C, P = o.OutletState.CLOSED, o.OutletState.PAPER_OPEN
ENTER, EXIT = o.OutletEvent.ENTER_PAPER_DOOR, o.OutletEvent.EXIT_PAPER_DOOR


@pytest.mark.parametrize(
    ("edge", "target"), list(o.OUTLET_EDGES.items()), ids=lambda v: str(v)
)
def test_legal_edge(edge, target) -> None:
    state, event = edge
    assert o.transition(state, event, mode=o.OrderMode.PAPER, confirmed=True) == target


def test_every_illegal_pair_is_refused() -> None:
    for state, event in itertools.product(o.OutletState, o.OutletEvent):
        if (state, event) in o.OUTLET_EDGES:
            continue
        with pytest.raises(o.OrderOutletTransitionIllegal) as refused:
            o.transition(state, event, mode=o.OrderMode.PAPER, confirmed=True)
        assert refused.value.code == "ORDER_OUTLET_TRANSITION_ILLEGAL"
        assert refused.value.from_state == state and refused.value.event == event


def test_the_door_does_not_open_without_a_confirmation() -> None:
    with pytest.raises(o.OrderOutletTransitionIllegal):
        o.transition(C, ENTER, mode=o.OrderMode.PAPER, confirmed=False)


def test_a_live_mode_request_is_refused_with_its_own_code() -> None:
    with pytest.raises(o.OrderModeLiveClosed) as refused:
        o.transition(C, ENTER, mode=o.OrderMode.LIVE, confirmed=True)
    assert refused.value.code == "ORDER_MODE_LIVE_CLOSED"
    with pytest.raises(o.OrderModeLiveClosed):
        with o.paper_order_scope(o.OrderMode.LIVE, confirmed=True):
            pass


def test_the_mode_is_a_closed_enum_never_a_free_string() -> None:
    assert {m.value for m in o.OrderMode} == {"paper", "live"}
    assert o.order_mode("paper") is o.OrderMode.PAPER
    for raw in ("sim", "", "PAPER", None, 1):
        with pytest.raises(OperationRefused) as refused:
            o.order_mode(raw)
        assert refused.value.code == "INVALID_ARGUMENT"
    assert finance.PaperSubmitParams.model_fields["mode"].annotation is o.OrderMode
    assert PlanMode is o.OrderMode
    assert DCAPlan.model_fields["mode"].annotation is o.OrderMode
    with pytest.raises(ValueError):
        finance.PaperSubmitParams.model_validate(
            {"account_id": "a1", "symbol": "X", "side": "buy", "qty": 1, "mode": "sim"}
        )


def test_no_money_call_runs_while_the_outlet_is_closed() -> None:
    from tests.finance import _venue_declared as venue

    declarations = venue.declarations()
    args: dict = {}
    with pytest.raises(o.OrderOutletClosed):
        o.guard_child_call(
            declarations, "emerald-exchange", "emerald_orders_submit", args
        )
    with o.paper_order_scope(o.OrderMode.PAPER, confirmed=True):
        o.guard_child_call(
            declarations, "emerald-exchange", "emerald_orders_submit", args
        )
    with pytest.raises(o.OrderOutletClosed):
        o.guard_child_call(
            declarations, "emerald-exchange", "emerald_orders_submit", args
        )


def test_the_outlet_closes_again_when_the_submit_fails() -> None:
    with pytest.raises(RuntimeError, match="boom"):
        with o.paper_order_scope(o.OrderMode.PAPER, confirmed=True):
            raise RuntimeError("boom")
    assert o._outlet.get() is C


def test_the_door_cannot_be_entered_while_it_is_open() -> None:
    with o.paper_order_scope(o.OrderMode.PAPER, confirmed=True):
        with pytest.raises(o.OrderOutletTransitionIllegal):
            with o.paper_order_scope(o.OrderMode.PAPER, confirmed=True):
                pass
        assert o._outlet.get() is P
