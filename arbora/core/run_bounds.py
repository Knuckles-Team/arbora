"""What a run may use, from the configuration.

``ARBORA_RUN_BOUNDS`` holds the bounds of the operator (ARBORA-CAPACITY-R752.7). Arbora
has no bound of its own on the number of steps of a plan.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.core.model_registry import longest_wait_seconds

if TYPE_CHECKING:
    from arbora.core.settings import RuntimeConfig

__all__ = ["NO_BOUND", "RunBounds", "configured", "lower", "within_bounds"]

#: A count that no run reaches, for a harness field that needs a number.
NO_BOUND = 2**31 - 1


def lower(*limits: Any) -> Any:
    """The lowest limit that is set; ``None`` where none is."""
    return min((limit for limit in limits if limit is not None), default=None)


class RunBounds(BaseModel):
    """The bounds of each run; ``None`` means that there is none."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    #: Model requests of the run.
    requests: int | None = Field(default=50, ge=1)
    #: Input and output tokens of the run together.
    tokens: int | None = Field(default=None, ge=1)
    #: Tool calls of the run.
    tool_calls: int | None = Field(default=None, ge=1)
    #: Seconds in which the run works. The time in which it only waits does not count.
    seconds: float = Field(default=600.0, gt=0, allow_inf_nan=False)
    #: Seconds from the start of the run to its end, with all its waiting.
    open_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    #: Steps of a dependency plan.
    steps: int | None = Field(default=None, ge=1)
    #: How often a call that arbora refused for a moment is sent again, and for how long
    #: the run waits for it (ARBORA-A2A-R038.3).
    ready_tries: int = Field(default=20, ge=0)
    ready_seconds: float = Field(default=60.0, ge=0, allow_inf_nan=False)
    #: After how many equal calls with the equal answer the model is told so, and after how
    #: many the step ends; 0 is never. An agent that asks again until a long job is done
    #: needs more.
    repeated_call_hint: int = Field(default=3, ge=0)
    repeated_call_end: int = Field(default=10, ge=0)


def configured(config: RuntimeConfig) -> RunBounds:
    """What the operator allows a run."""
    return RunBounds(**config.run_bounds)


def within_bounds(plan: Any, config: RuntimeConfig) -> Any:
    """``plan`` with the bounds of the operator (ARBORA-CAPACITY-R752.7)."""
    bounds = configured(config)
    return replace(
        plan,
        budget=replace(
            plan.budget,
            request_limit=bounds.requests,
            tool_calls_limit=bounds.tool_calls or NO_BOUND,
            total_tokens_limit=lower(plan.budget.total_tokens_limit, bounds.tokens),
            timeout_seconds=bounds.seconds,
            max_held_seconds=_longest_wait(config),
            max_open_seconds=bounds.open_seconds,
        ),
        harness=replace(
            plan.harness,
            repeated_call_hint=bounds.repeated_call_hint,
            repeated_call_end=bounds.repeated_call_end,
        ),
    )


def _longest_wait(config: RuntimeConfig) -> float:
    """The door ends each wait with a reason of its own; the harness only catches the rest."""
    return min(NO_BOUND, _longest_pause(config) + longest_wait_seconds(config) + 60)


def _longest_pause(config: RuntimeConfig) -> float:
    """How long a person may pause a run; the harness takes only a finite number."""
    most = config.run_pause_max_s
    return float(NO_BOUND) if most is None else most
