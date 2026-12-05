"""A dedicated tool is added only when the measured failure rate demands it (ARBORA-FLEET-R092.6)."""

from __future__ import annotations

import pytest

from arbora.evals.report import (
    DEDICATED_TOOL_THRESHOLD,
    DedicatedToolRefused,
    Report,
    build_report,
    dedicated_tool_candidates,
    require_candidate,
)
from arbora.evals.score import FailureKind, TaskScore


def _report(
    rate_by_family: dict[str, float], kind: FailureKind = FailureKind.WRONG_OP
) -> Report:
    scores = []
    for family, rate in rate_by_family.items():
        total = 10
        for index in range(total):
            passed = index < round(rate * total)
            scores.append(
                TaskScore(
                    task=f"{family}-{index}",
                    area="graph",
                    family=family,
                    first_try=passed,
                    calls=2,
                    failure_kind=None if passed else kind,
                )
            )
    return build_report(
        scores,
        profile="reference",
        suite_digest="sha256:" + "0" * 64,
        engine_version="1",
    )


@pytest.mark.spec("ARBORA-FLEET-R092.6")
def test_family_below_threshold_twice_is_listed_and_one_miss_is_not() -> None:
    assert DEDICATED_TOOL_THRESHOLD == 0.80
    low, fine = {"a.low": 0.5, "b.fine": 0.9}, {"a.low": 0.9, "b.fine": 0.9}
    twice = dedicated_tool_candidates(_report(low), _report(low))
    assert [c.family for c in twice] == ["a.low"]
    assert twice[0].failures == {"wrong_op": 5} and twice[0].rate == 0.5
    assert dedicated_tool_candidates(_report(fine), _report(low)) == []
    assert dedicated_tool_candidates(_report(low), _report(fine)) == []
    missing = dedicated_tool_candidates(_report({"b.fine": 0.9}), _report(low))
    assert missing == []
    imaginary = _report(low, FailureKind.HALLUCINATED_CAPABILITY)
    assert dedicated_tool_candidates(imaginary, imaginary) == []

    listed = _report(low).model_copy(update={"dedicated_tool_candidates": twice})
    require_candidate("a.low", listed)
    with pytest.raises(DedicatedToolRefused) as refused:
        require_candidate("b.fine", listed)
    assert refused.value.code == "DEDICATED_TOOL_NOT_EARNED"
    assert [
        c.family
        for c in build_report(
            list(_report(low).tasks),
            profile="p",
            suite_digest="s",
            engine_version="1",
            baseline=_report(low),
        ).dedicated_tool_candidates
    ] == ["a.low"]
