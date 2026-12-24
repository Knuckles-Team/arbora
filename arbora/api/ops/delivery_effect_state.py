"""The state of one delivery write to a code host (ARBORA-OPS-R896.12).

The reservation in the engine key-value store holds one record for each step: its state, the
exact request and the end time of the call. ``EDGES`` is the only list of legal moves and
``transition`` the only way to make one. A call that has not ended is ``sending`` until its end
time plus a margin for the clocks of two hosts. After a lost answer the code host may still
work on the call, so "it knows nothing about this" never makes the step free: only the same
request with the same key may be sent again, and the code host applies one key once.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final

__all__ = [
    "CALLING",
    "CALL_LIMIT_S",
    "EDGES",
    "INITIAL",
    "TERMINALS",
    "DeliveryEvent",
    "DeliveryRecord",
    "DeliveryState",
    "DeliveryTransitionRefused",
    "transition",
]

#: The call is cut off after this time in the process that makes it.
CALL_LIMIT_S: Final = 300
#: What the clocks of two hosts may differ, and the time to write the outcome.
_MARGIN_MS: Final = 60_000
DELIVERY_TRANSITION_ILLEGAL: Final = "DELIVERY_TRANSITION_ILLEGAL"


class DeliveryState(StrEnum):
    """What is known about one delivery write."""

    ABSENT = "absent"
    SENDING = "sending"
    RESENDING = "resending"
    UNKNOWN = "unknown"
    REPEATABLE = "repeatable"
    DONE = "done"


class DeliveryEvent(StrEnum):
    """What happens to a delivery write."""

    RESERVE = "reserve"
    REFUSE = "refuse"
    LOSE = "lose"
    MISS = "miss"
    CONFIRM = "confirm"


_S, _E = DeliveryState, DeliveryEvent

#: A step without a record.
INITIAL: Final = _S.ABSENT
TERMINALS: Final = (_S.DONE,)
#: A process is making the call, until its end time.
CALLING: Final = frozenset({_S.SENDING, _S.RESENDING})

#: ``reserve`` comes before the call; ``refuse`` is a refusal before anything was sent, which
#: frees a first call only, because an earlier lost one may still be applied;
#: ``lose`` is an answer that nobody has, also after the end time; ``miss`` is a code host
#: that has no record of the key; ``confirm`` is a receipt, from the call or a later read.
EDGES: Final[Mapping[tuple[DeliveryState, DeliveryEvent], DeliveryState]] = (
    MappingProxyType(
        {
            (_S.ABSENT, _E.RESERVE): _S.SENDING,
            (_S.REPEATABLE, _E.RESERVE): _S.RESENDING,
            (_S.SENDING, _E.REFUSE): _S.ABSENT,
            (_S.SENDING, _E.LOSE): _S.UNKNOWN,
            (_S.SENDING, _E.CONFIRM): _S.DONE,
            (_S.RESENDING, _E.REFUSE): _S.REPEATABLE,
            (_S.RESENDING, _E.LOSE): _S.UNKNOWN,
            (_S.RESENDING, _E.CONFIRM): _S.DONE,
            (_S.UNKNOWN, _E.MISS): _S.REPEATABLE,
            (_S.UNKNOWN, _E.CONFIRM): _S.DONE,
            (_S.REPEATABLE, _E.MISS): _S.REPEATABLE,
            (_S.REPEATABLE, _E.CONFIRM): _S.DONE,
        }
    )
)


class DeliveryTransitionRefused(RuntimeError):
    """An event the state does not accept; the record does not change."""

    machine = "delivery_effect"

    def __init__(self, state: DeliveryState, event: DeliveryEvent) -> None:
        self.code = DELIVERY_TRANSITION_ILLEGAL
        self.from_state = state
        self.event = event
        self.args = (f"{self.code}: {state.value} does not accept {event.value}",)


def transition(state: DeliveryState, event: DeliveryEvent) -> DeliveryState:
    """The state ``event`` leads to, or :class:`DeliveryTransitionRefused`."""
    try:
        return EDGES[(state, event)]
    except KeyError:
        raise DeliveryTransitionRefused(state, event) from None


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    """The one record of a step, as the engine keeps it."""

    state: DeliveryState = INITIAL
    #: The exact request; another one never takes its place while it may be applied.
    request: Mapping[str, Any] = MappingProxyType({})
    #: When the call of ``sending`` is cut off, in milliseconds.
    ends_at_ms: int = 0
    receipt: Mapping[str, Any] | None = None

    def after(self, event: DeliveryEvent, **changes: Any) -> DeliveryRecord:
        return replace(self, state=transition(self.state, event), **changes)

    def running_ms(self, now_ms: int) -> int:
        """How long the call may still run, the margin included."""
        calling = self.state in CALLING
        return max(0, self.ends_at_ms + _MARGIN_MS - now_ms) if calling else 0

    def seen_at(self, now_ms: int) -> DeliveryRecord:
        """The record as it counts now: a call past its end time has lost its answer."""
        lost = self.state in CALLING and not self.running_ms(now_ms)
        return self.after(DeliveryEvent.LOSE) if lost else self

    def other_than(self, request: Mapping[str, Any]) -> bool:
        """Whether the step already stands for another request."""
        return self.state is not DeliveryState.ABSENT and dict(self.request) != request

    def encoded(self) -> bytes:
        return json.dumps(
            {
                "state": self.state.value,
                "request": dict(self.request),
                "ends_at_ms": self.ends_at_ms,
                "receipt": dict(self.receipt) if self.receipt else None,
            }
        ).encode()

    @classmethod
    def decoded(cls, raw: bytes) -> DeliveryRecord:
        value = json.loads(raw)
        return cls(**{**value, "state": DeliveryState(value["state"])})
