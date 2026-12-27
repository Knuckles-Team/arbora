"""A recommendation surfaces only when no safety bound withholds it (ARBORA-OPS-R862)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke.recommendation_gate import (
    SAFETY_CODES,
    gate_recommendation,
    gate_result,
)
from arbora.security.operation_result import OpError, OpResult

pytestmark = pytest.mark.spec("ARBORA-OPS-R862")


def _answer(*outcomes: dict[str, Any]) -> dict[str, Any]:
    """What the engine answers: one sealed record for each decision."""
    return {"records": [{"record_id": "r", "outcome": each} for each in outcomes]}


SELECTED = {"outcome": "selected", "selected": [{"option": "search"}]}
UNSURE = {"outcome": "abstained", "reasons": [{"code": "NO_CANDIDATES"}]}


def _withheld(code: str) -> dict[str, Any]:
    reason = {"code": code, "detail": "bound-7: 12 ms above 10 ms"}
    return {"outcome": "abstained", "reasons": [{"code": "OTHER"}, reason]}


def test_an_answer_within_its_bounds_is_shown_unchanged() -> None:
    for outcome in (SELECTED, UNSURE):
        for op_id in ("eg.query.Decide", "eg.query.DecideText"):
            result = OpResult(_answer(outcome))
            assert gate_result(op_id, result) is result
    other = OpResult({"answer": 1})
    assert gate_result("eg.query.Other", other) is other


@pytest.mark.parametrize("code", sorted(SAFETY_CODES))
def test_one_withheld_record_holds_back_the_answer(code: str) -> None:
    refused = gate_result(
        "eg.query.Decide", OpResult(_answer(SELECTED, _withheld(code)))
    )
    assert isinstance(refused, OpError) and refused.code == "POLICY_DENIED"
    assert refused.details == {
        "reason": "recommendation_withheld",
        "code": code,
        "detail": "bound-7: 12 ms above 10 ms",
    }


@pytest.mark.parametrize(
    "answer", [None, {}, {"records": []}, {"records": [{}]}, _answer({}), [SELECTED]]
)
def test_an_answer_without_a_readable_record_is_refused(answer: Any) -> None:
    refused = gate_recommendation(answer)
    assert isinstance(refused, OpError) and refused.code == "POLICY_DENIED"
    assert refused.details == {"reason": "safety_verdict_absent"}
