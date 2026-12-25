"""What became of a confirmed call (ARBORA-OPS-R901.1).

The engine's lease knows whether a plan was used. How the call ended is in one place, the
row of the effect journal, which is written before the lease is spent and before the call
goes out. The state is computed from both facts by the edges of the plan machine; nothing
stores it a second time.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.audit import CALL_OVER_MS, EffectRow
from arbora.api.invoke.plan import PlanEvent, PlanState, plan_state, transition
from arbora.security.operation_result import OpResult

__all__ = ["plan_outcome"]


def plan_outcome(
    lease: Mapping[str, Any], row: EffectRow | None, now_ms: int
) -> PlanState:
    """The state of the plan, from its lease and the journal row of its call.

    A row proves that the confirmation was taken, also when the process ended before the
    lease was spent. A spent lease without a row proves that something was begun and not
    how it ended. Neither is ever shown as not begun.
    """
    state = plan_state(lease, now_ms)
    if row is None:
        used = state is PlanState.CONSUMED
        return transition(state, PlanEvent.LOSE) if used else state
    begun = transition(transition(PlanState.ISSUED, PlanEvent.CONSUME), PlanEvent.BEGIN)
    event = _ending(row, now_ms)
    return begun if event is None else transition(begun, event)


def _ending(row: EffectRow, now_ms: int) -> PlanEvent | None:
    """How the call ended; ``None`` while its process may still be making it."""
    if row.outcome is not None:
        done = isinstance(row.outcome, OpResult)
        return PlanEvent.FINISH_OK if done else PlanEvent.FINISH_ERR
    cut_off = row.changed_at_ms + CALL_OVER_MS
    return PlanEvent.LOSE if now_ms > cut_off else None
