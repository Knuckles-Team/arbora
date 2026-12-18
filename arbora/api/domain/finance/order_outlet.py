"""The order outlet guard (ARBORA-DATA-MARKET-R007.8).

A recommendation reaches an order only as a staged proposal (``market.order.stage``, R007.7)
that a human confirms (R070). A tool that moves money is known by what the admitted connector declares it to be (a money
capability), never by a name. The host admits exactly one call to it: a paper submit made
by the paper order door. A cancel is a write capability of its own. Any other call through the governed fleet call refuses ``ORDER_OUTLET_CLOSED``. A new path that places an order
therefore fails closed instead of bypassing the stage door.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.api.domain.finance.venue_capabilities import ORDERS_SUBMIT
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.capability_definitions import MONEY_CAPABILITIES

__all__ = [
    "OUTLET_EDGES",
    "OrderMode",
    "OrderModeLiveClosed",
    "OrderOutletClosed",
    "OrderOutletTransitionIllegal",
    "OutletEvent",
    "OutletState",
    "guard_child_call",
    "moves_money",
    "order_mode",
    "paper_order_scope",
    "transition",
]


class OrderMode(StrEnum):
    """The closed set of order modes, set when a proposal is staged and never changed."""

    PAPER = "paper"
    LIVE = "live"


class OutletState(StrEnum):
    CLOSED = "closed"
    PAPER_OPEN = "paper_open"


class OutletEvent(StrEnum):
    ENTER_PAPER_DOOR = "enter_paper_door"
    EXIT_PAPER_DOOR = "exit_paper_door"


#: The two legal edges of the ``OrderOutlet`` machine (ARBORA-DATA-MARKET-R007.9).
#: ``enter_paper_door`` also needs the guards ``mode_is_paper`` and ``confirmed``.
OUTLET_EDGES: Mapping[tuple[OutletState, OutletEvent], OutletState] = MappingProxyType(
    {
        (OutletState.CLOSED, OutletEvent.ENTER_PAPER_DOOR): OutletState.PAPER_OPEN,
        (OutletState.PAPER_OPEN, OutletEvent.EXIT_PAPER_DOOR): OutletState.CLOSED,
    }
)
_ENTER_GUARDS = frozenset({"mode_is_paper", "confirmed"})


class OrderOutletClosed(OperationRefused):
    """A call to the venue order tool that is not a cancel or the paper door's submit."""

    def __init__(self, reason: str) -> None:
        super().__init__("ORDER_OUTLET_CLOSED", {"reason": reason})


class OrderModeLiveClosed(OperationRefused):
    """A live order was requested; arbora serves the paper mode only."""

    def __init__(self) -> None:
        super().__init__(
            "ORDER_MODE_LIVE_CLOSED",
            {
                "reason": "arbora serves paper orders only; a live order has no door here"
            },
        )


class OrderOutletTransitionIllegal(RuntimeError):
    code = "ORDER_OUTLET_TRANSITION_ILLEGAL"
    machine = "order_outlet"

    def __init__(self, state: OutletState, event: OutletEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")
        self.from_state = state
        self.event = event


def order_mode(raw: object) -> OrderMode:
    """The closed ``OrderMode`` of a request value; anything else is an invalid argument."""
    try:
        return OrderMode(str(raw))
    except ValueError:
        raise OperationRefused(
            "INVALID_ARGUMENT", {"reason": "mode is one of paper, live"}
        ) from None


def transition(
    state: OutletState,
    event: OutletEvent,
    *,
    mode: OrderMode = OrderMode.PAPER,
    confirmed: bool = False,
) -> OutletState:
    """The one function that decides every outlet edge.

    Entering the door with a live mode refuses ``ORDER_MODE_LIVE_CLOSED``; entering
    without a confirmation, or any pair that is not an edge, is illegal.
    """
    target = OUTLET_EDGES.get((state, event))
    if target is None:
        raise OrderOutletTransitionIllegal(state, event)
    if event is OutletEvent.ENTER_PAPER_DOOR:
        if mode is not OrderMode.PAPER:
            raise OrderModeLiveClosed
        if not confirmed:
            raise OrderOutletTransitionIllegal(state, event)
    return target


_outlet: ContextVar[OutletState] = ContextVar(
    "order_outlet", default=OutletState.CLOSED
)


@contextmanager
def paper_order_scope(mode: OrderMode, *, confirmed: bool) -> Iterator[None]:
    """Open the outlet for the paper order door's own submit, and close it on exit.

    ``confirmed`` is the confirmation of the order's digest (R070) or of the recurring
    plan the owner confirmed (R006); the caller passes what the pipeline proved.
    """
    opened = transition(
        _outlet.get(), OutletEvent.ENTER_PAPER_DOOR, mode=mode, confirmed=confirmed
    )
    token = _outlet.set(opened)
    try:
        yield
    finally:
        _outlet.set(transition(_outlet.get(), OutletEvent.EXIT_PAPER_DOOR))
        _outlet.reset(token)


def _declared_capabilities(declarations: Any, server: str) -> dict[str, str]:
    """Tool name -> capability id, from the admitted connector's own declaration."""
    if declarations is None or declarations.deployed_pack(server) is None:
        return {}
    declared = declarations.declaration_of(server) or {}
    rows = declared.get("capabilities")
    found: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, Mapping) and row.get("tool") and row.get("id"):
            found[str(row["tool"])] = str(row["id"])
    return found


def moves_money(declarations: Any, server: str, tool: str) -> bool:
    """Whether the declared tool places or changes an order or moves funds.

    A tool is money when its connector declares it under a money capability. A tool the
    connector leaves unclassified counts as money when the same connector declares any
    money capability and the tool is not declared read-only: a connector that moves
    money cannot hide a write by leaving it out. Nothing here names a connector.
    """
    capabilities = _declared_capabilities(declarations, server)
    if tool in capabilities:
        return capabilities[tool] in MONEY_CAPABILITIES
    if not MONEY_CAPABILITIES.intersection(capabilities.values()):
        return False
    return declarations.effect_class(server, tool) != "read_only"


def guard_child_call(declarations: Any, server: str, tool: str, arguments: Any) -> None:
    """Refuse a money tool call that is not the paper door's own submit.

    A cancel places nothing: its connector declares it as the order-cancel
    capability, which is not a money capability, so it is never refused here.
    The submit is admitted only inside the paper door, by what the connector
    declared the tool to be, never by an argument the caller sends.
    """
    if not moves_money(declarations, server, tool):
        return
    declared = _declared_capabilities(declarations, server).get(tool)
    if declared == ORDERS_SUBMIT and _outlet.get() is OutletState.PAPER_OPEN:
        return
    raise OrderOutletClosed(
        "an order is staged with market.order.stage and confirmed by a human"
    )
