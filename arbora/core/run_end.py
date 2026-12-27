"""How a run ended: one closed list of reasons, each with exactly one state.

Every way in which arbora records the end of a harness run reads this list
(ARBORA-A2A-R038). Only a run that the harness completed has a result.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal

__all__ = [
    "CANCELLED",
    "RUN_END_STATES",
    "RUN_NOT_COMPLETED",
    "RunEnd",
    "RunEnded",
    "end_of",
    "require_completed",
    "run_end_details",
]

EndState = Literal["succeeded", "failed", "cancelled"]


#: The person who started the run asked to stop it, or stopped all agents.
CANCELLED = "CANCELLED_BY_PERSON"
#: The code of an operation whose run ended without a result.
RUN_NOT_COMPLETED = "RUN_NOT_COMPLETED"


class RunEnd(StrEnum):
    """Why a harness run ended."""

    COMPLETED = "COMPLETED"
    RUN_FAILED = "RUN_FAILED"
    REQUESTS_USED_UP = "REQUESTS_USED_UP"
    TOKENS_USED_UP = "TOKENS_USED_UP"
    #: The budget of the whole tree of agents (ARBORA-A2A-R043.4).
    BUDGET_USED_UP = "BUDGET_USED_UP"
    #: What the tree used could not be read or written, so nobody knows what is left.
    BUDGET_NOT_KNOWN = "BUDGET_NOT_KNOWN"
    #: The budget limits the cost, and the operator named no price for the model.
    PRICE_NOT_KNOWN = "PRICE_NOT_KNOWN"
    #: The operator took the model that the person had chosen out of the registry.
    MODEL_GONE = "MODEL_GONE"
    TOOL_CALLS_USED_UP = "TOOL_CALLS_USED_UP"
    TIME_USED_UP = "TIME_USED_UP"
    WAITED_TOO_LONG = "WAITED_TOO_LONG"
    OPEN_TOO_LONG = "OPEN_TOO_LONG"
    ANSWER_CUT_OFF = "ANSWER_CUT_OFF"
    #: The content filter of the model, or an error of it, ended the answer.
    ANSWER_FILTERED = "ANSWER_FILTERED"
    ANSWER_BROKEN = "ANSWER_BROKEN"
    #: A bound that the harness names in words that arbora does not know.
    BOUND_MET = "BOUND_MET"
    #: The model repeated one refused call without a change.
    REFUSED_AGAIN = "REFUSED_AGAIN"
    #: Too many of its questions are open or were answered with a no.
    QUESTIONS_USED_UP = "QUESTIONS_USED_UP"
    PLAN_TOO_LONG = "PLAN_TOO_LONG"
    #: Arbora ended the run while it waited for a place, or while a person had paused it.
    NO_PLACE_AT_MODEL = "NO_PLACE_AT_MODEL"
    PAUSED_TOO_LONG = "PAUSED_TOO_LONG"
    #: A connector was still being read when the time that a run waits for it was over.
    CONNECTOR_NOT_READY = "CONNECTOR_NOT_READY"
    STOPPED_BY_RULE = "STOPPED_BY_RULE"
    #: What the run did, or its answer, could not be written to its record.
    EVENTS_NOT_STORED = "EVENTS_NOT_STORED"
    RUN_CANCELLED = "RUN_CANCELLED"
    #: The harness gave no end that arbora knows, so nobody may take it for a result.
    END_UNKNOWN = "END_UNKNOWN"


RUN_END_STATES: Mapping[RunEnd, EndState] = MappingProxyType(
    {
        RunEnd.COMPLETED: "succeeded",
        RunEnd.RUN_FAILED: "failed",
        RunEnd.REQUESTS_USED_UP: "failed",
        RunEnd.TOKENS_USED_UP: "failed",
        RunEnd.BUDGET_USED_UP: "failed",
        RunEnd.BUDGET_NOT_KNOWN: "failed",
        RunEnd.PRICE_NOT_KNOWN: "failed",
        RunEnd.MODEL_GONE: "failed",
        RunEnd.TOOL_CALLS_USED_UP: "failed",
        RunEnd.TIME_USED_UP: "failed",
        RunEnd.WAITED_TOO_LONG: "failed",
        RunEnd.OPEN_TOO_LONG: "failed",
        RunEnd.ANSWER_CUT_OFF: "failed",
        RunEnd.ANSWER_FILTERED: "failed",
        RunEnd.ANSWER_BROKEN: "failed",
        RunEnd.BOUND_MET: "failed",
        RunEnd.REFUSED_AGAIN: "failed",
        RunEnd.QUESTIONS_USED_UP: "failed",
        RunEnd.PLAN_TOO_LONG: "failed",
        RunEnd.NO_PLACE_AT_MODEL: "failed",
        RunEnd.PAUSED_TOO_LONG: "failed",
        RunEnd.CONNECTOR_NOT_READY: "failed",
        RunEnd.STOPPED_BY_RULE: "failed",
        RunEnd.EVENTS_NOT_STORED: "failed",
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
    ("was refused again and again", RunEnd.REFUSED_AGAIN),
)

#: What the harness writes about an answer that the model did not end itself.
_FAULTS = (
    ("ended by its content filter", RunEnd.ANSWER_FILTERED),
    ("ended by an error", RunEnd.ANSWER_BROKEN),
)

#: The ends that a text of the harness says more about.
_NAMED: Mapping[RunEnd, tuple[tuple[str, RunEnd], ...]] = MappingProxyType(
    {RunEnd.BOUND_MET: _BOUNDS, RunEnd.RUN_FAILED: _FAULTS}
)


def _said(reason: RunEnd, detail: str) -> str:
    return detail or reason.value


class RunEnded(RuntimeError):
    """A run ended without a result; ``reason`` says why."""

    def __init__(
        self,
        reason: RunEnd,
        usage: Mapping[str, Any] | None = None,
        *,
        detail: str = "",
    ) -> None:
        super().__init__(_said(reason, detail))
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
    named = _NAMED.get(end, ())
    return next((met for part, met in named if part in str(error)), end)


def require_completed(result: Any) -> Any:
    """``result`` when the harness completed the run.

    Raises:
        RunEnded: the run ended in any other way, so what it holds is no result.
    """
    end = end_of(getattr(result, "status", None), getattr(result, "error", None))
    if end is not RunEnd.COMPLETED:
        raise RunEnded(end, getattr(result, "usage", None))
    return result


_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}")


def _names_a_run(details: Mapping[str, Any], name: str) -> bool:
    return _RUN_ID.fullmatch(str(details.get(name) or "")) is not None


def run_end_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The closed words of a refusal ``RUN_NOT_COMPLETED``: the end and what names the run."""
    known = {
        "end_reason": details.get("end_reason") in set(RunEnd),
        "run_id": _names_a_run(details, "run_id"),
        "attempt": _names_a_run(details, "attempt"),
    }
    return {name: str(details[name]) for name, good in known.items() if good}
