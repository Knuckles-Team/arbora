"""The effect of an operation of arbora or the engine that depends on its arguments."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.hidden_removals import removal_in
from arbora.api.registry import Confirm, Effect

__all__ = ["local_effective_op"]


def local_effective_op(op: Any, params: Mapping[str, Any]) -> Any:
    """An op whose gate depends on its own params; others stand as declared.

    A composed run carrying an approved write list is plan-gated
    (ARBORA-PTE-R005), and so is an engine call that removes data (ARBORA-OPS-R867.13).
    """
    if removal_in(op.id, params) and op.effect is Effect.WRITE:
        gated = {"effect": Effect.DESTRUCTIVE, "confirm": Confirm.PLAN}
        return op.model_copy(update=gated)
    if op.id != "execution.run":
        return op
    from arbora.api.ops.composed_execution import plan_gated_op

    return plan_gated_op(op, params)
