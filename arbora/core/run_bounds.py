"""What a run may use, from the configuration.

``ARBORA_RUN_BOUNDS`` holds the bounds of the operator (ARBORA-CAPACITY-R752.7). Arbora
has no bound of its own on the number of steps of a plan.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from arbora.core.model_registry import longest_wait_seconds

if TYPE_CHECKING:
    from arbora.core.settings import RuntimeConfig

__all__ = [
    "NO_BOUND",
    "ProgramLimits",
    "RunBounds",
    "said_at_the_start",
    "configured",
    "lower",
    "within_bounds",
]

#: A count that no run reaches, for a harness field that needs a number.
NO_BOUND = 2**31 - 1


def lower(*limits: Any) -> Any:
    """The lowest limit that is set; ``None`` where none is."""
    return min((limit for limit in limits if limit is not None), default=None)


class ProgramLimits(BaseModel):
    """What one program of a run may use (ARBORA-PTE-R004).

    The text of a model runs as a program, and its calls are the calls of the run.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    #: Seconds in which the program works. Waiting for a tool or a person does not count.
    seconds: float = Field(default=30.0, gt=0, allow_inf_nan=False)
    memory_mb: int = Field(default=128, ge=16)
    #: Calls of tools in one program, and after how many changes a person is asked for more.
    calls: int = Field(default=1_000, ge=1)
    changes: int = Field(default=20, ge=1)
    #: Reads and changes of all programs of the run together.
    run_reads: int = Field(default=1_000, ge=1)
    run_changes: int = Field(default=1_000, ge=1)
    #: Characters that the model reads of what a program printed.
    printed_chars: int = Field(default=4_000, ge=1)
    #: Programs with a fault, one after the other, before the run ends.
    faults: int = Field(default=10, ge=1)
    #: Seconds that a program waits in its place for the word of a person, and how many
    #: programs of this process may wait so. Past either the run is put aside, and it goes
    #: on after the decision (ARBORA-PTE-R005.1).
    wait_seconds: float = Field(default=900.0, ge=0, allow_inf_nan=False)
    waiting: int = Field(default=32, ge=0)
    #: Questions of the run that are open or were answered with a no, before the run ends.
    questions: int = Field(default=20, ge=1)
    #: Layers of its process without which no program runs (ARBORA-PTE-R008).
    layers: tuple[str, ...] = ()

    @field_validator("layers", mode="before")
    @classmethod
    def _from_json(cls, value: Any) -> Any:
        return tuple(value) if isinstance(value, list) else value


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
    program: ProgramLimits = Field(default_factory=ProgramLimits)


def configured(config: RuntimeConfig) -> RunBounds:
    """What the operator allows a run."""
    return RunBounds(**config.run_bounds)


def said_at_the_start(bounds: RunBounds) -> str:
    """Which bounds a run does not have, so that nobody is surprised by one."""
    free = [name for name, value in bounds if value is None]
    return f"a run has no limit for: {', '.join(free) or 'nothing'} (ARBORA_RUN_BOUNDS)"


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
            program=_program(bounds.program),
        ),
    )


def _program(limits: ProgramLimits) -> Any:
    """Each bound of a program as the operator set it; the harness has none of its own."""
    from meristem.harness.program_bounds import ProgramBounds

    return ProgramBounds(
        seconds=limits.seconds,
        memory_bytes=limits.memory_mb * 1024 * 1024,
        calls=limits.calls,
        changes=limits.changes,
        run_reads=limits.run_reads,
        run_changes=limits.run_changes,
        printed_chars=limits.printed_chars,
        faults=limits.faults,
        layers=limits.layers,
    )


def _longest_wait(config: RuntimeConfig) -> float:
    """The door ends each wait with a reason of its own; the harness only catches the rest."""
    return min(NO_BOUND, _longest_pause(config) + longest_wait_seconds(config) + 60)


def _longest_pause(config: RuntimeConfig) -> float:
    """How long a person may pause a run; the harness takes only a finite number."""
    most = config.run_pause_max_s
    return float(NO_BOUND) if most is None else most
