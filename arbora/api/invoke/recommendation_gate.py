"""Surface a recommendation only when no safety bound withholds it (ARBORA-OPS-R862).

The one result gate of the engine ``Decide`` answers, called at the invoke result
chokepoint so MCP, HTTP and A2A all pass it. The engine checks the safety bounds of the
pinned policy itself. A bound that is exceeded, or that has no usable measurement, turns
the outcome of the sealed record into an abstention with a code of its own. Such a record
is refused ``POLICY_DENIED`` with what the engine said, and so is an answer without a
readable record. The gate writes nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.security.operation_result import OpError, OpResult

DECIDE_OPS = frozenset({"eg.query.Decide", "eg.query.DecideText"})
#: The codes with which the engine withholds an answer for a safety bound
#: (MEDULLA-DECISION-ENGINE-R001.100.2).
SAFETY_CODES = frozenset(
    {
        "SAFETY_BOUND_EXCEEDED",
        "SAFETY_MEASUREMENT_MISSING",
        "SAFETY_MEASUREMENT_STALE",
        "SAFETY_UNIT_MISMATCH",
    }
)


def _records(answer: Any) -> list[Any]:
    """The sealed records of an answer; one that can not be read stands as ``None``."""
    held = answer.get("records") if isinstance(answer, Mapping) else None
    return list(held) if isinstance(held, list | tuple) and held else [None]


def _refusal(record: Any) -> OpError | None:
    outcome = record.get("outcome") if isinstance(record, Mapping) else None
    if not isinstance(outcome, Mapping) or not isinstance(outcome.get("outcome"), str):
        return OpError("POLICY_DENIED", {"reason": "safety_verdict_absent"})
    for reason in outcome.get("reasons") or ():
        code = reason.get("code") if isinstance(reason, Mapping) else None
        if code in SAFETY_CODES:
            told = {"code": code, "detail": str(reason.get("detail", ""))}
            return OpError(
                "POLICY_DENIED", {"reason": "recommendation_withheld", **told}
            )
    return None


def gate_recommendation(answer: Any) -> OpError | None:
    """Why ``answer`` is not shown; one withheld record holds back all of them."""
    refused = (_refusal(record) for record in _records(answer))
    return next((each for each in refused if each is not None), None)


def gate_result(op_id: str, result: OpResult | OpError) -> OpResult | OpError:
    """Apply the gate to the result of a ``Decide`` operation; other results pass."""
    if op_id not in DECIDE_OPS or isinstance(result, OpError):
        return result
    return gate_recommendation(result.value) or result


__all__ = ["DECIDE_OPS", "gate_recommendation", "gate_result"]
