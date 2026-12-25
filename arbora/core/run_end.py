"""How a run ended: one closed list of reasons, each with exactly one state.

Every way in which arbora records the end of a harness run reads this list
(ARBORA-A2A-R038). Only a run that the harness completed has a result.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal

__all__ = ["RUN_END_STATES", "RunEnd", "RunEnded", "end_of", "require_completed"]

EndState = Literal["succeeded", "failed", "cancelled"]


class RunEnd(StrEnum):
    """Why a harness run ended."""

    COMPLETED = "COMPLETED"
    RUN_FAILED = "RUN_FAILED"
    REQUESTS_USED_UP = "REQUESTS_USED_UP"
    TOKENS_USED_UP = "TOKENS_USED_UP"
    TOOL_CALLS_USED_UP = "TOOL_CALLS_USED_UP"
    TIME_USED_UP = "TIME_USED_UP"
    WAITED_TOO_LONG = "WAITED_TOO_LONG"
    OPEN_TOO_LONG = "OPEN_TOO_LONG"
    ANSWER_CUT_OFF = "ANSWER_CUT_OFF"
    #: A bound that the harness names in words that arbora does not know.
    BOUND_MET = "BOUND_MET"
    STOPPED_BY_RULE = "STOPPED_BY_RULE"
    RUN_CANCELLED = "RUN_CANCELLED"
    #: The harness gave no end that arbora knows, so nobody may take it for a result.
    END_UNKNOWN = "END_UNKNOWN"


RUN_END_STATES: Mapping[RunEnd, EndState] = MappingProxyType(
    {
        RunEnd.COMPLETED: "succeeded",
        RunEnd.RUN_FAILED: "failed",
        RunEnd.REQUESTS_USED_UP: "failed",
        RunEnd.TOKENS_USED_UP: "failed",
        RunEnd.TOOL_CALLS_USED_UP: "failed",
        RunEnd.TIME_USED_UP: "failed",
        RunEnd.WAITED_TOO_LONG: "failed",
        RunEnd.OPEN_TOO_LONG: "failed",
        RunEnd.ANSWER_CUT_OFF: "failed",
        RunEnd.BOUND_MET: "failed",
        RunEnd.STOPPED_BY_RULE: "failed",
        RunEnd.RUN_CANCELLED: "cancelled",
        RunEnd.END_UNKNOWN: "failed",
    }
)

#: The end for each closed status of the harness; the text of a stop names its bound.
_OF_STATUS: Mapping[str, RunEnd] = MappingProxyType(
    {
        "completed": RunEnd.COMPLETED,
        "failed": RunEnd.RUN_FAILED,
        "stopped_budget": RunEnd.BOUND_MET,
        "stopped_requested": RunEnd.STOPPED_BY_RULE,
        "stopped_cancelled": RunEnd.RUN_CANCELLED,
    }
)

#: What the harness writes about the bound that a run met. The first one that fits counts.
_BOUNDS = (
    ("tool_calls_limit", RunEnd.TOOL_CALLS_USED_UP),
    ("request_limit", RunEnd.REQUESTS_USED_UP),
    ("tokens_limit", RunEnd.TOKENS_USED_UP),
    ("cut off at its length limit", RunEnd.ANSWER_CUT_OFF),
    ("timed out", RunEnd.TIME_USED_UP),
    ("waited too long", RunEnd.WAITED_TOO_LONG),
    ("was open too long", RunEnd.OPEN_TOO_LONG),
)


class RunEnded(RuntimeError):
    """A run ended without a result; ``reason`` says why."""

    def __init__(self, reason: RunEnd, usage: Mapping[str, Any] | None = None) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.usage = usage

    @property
    def state(self) -> EndState:
        """The state that every record of the run gets."""
        return RUN_END_STATES[self.reason]


def end_of(status: Any, error: Any = None) -> RunEnd:
    """The end that a harness result names, from its status and the text of its stop."""
    said = str(getattr(status, "value", status))
    end = _OF_STATUS.get(said, RunEnd.END_UNKNOWN)
    if end is not RunEnd.BOUND_MET:
        return end
    return next((met for part, met in _BOUNDS if part in str(error)), end)


def require_completed(result: Any) -> Any:
    """``result`` when the harness completed the run.

    Raises:
        RunEnded: the run ended in any other way, so what it holds is no result.
    """
    end = end_of(getattr(result, "status", None), getattr(result, "error", None))
    if end is not RunEnd.COMPLETED:
        raise RunEnded(end, getattr(result, "usage", None))
    return result
