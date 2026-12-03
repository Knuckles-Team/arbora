"""ARBORA-FLEET-R092.6: a dedicated tool is added only when the measured failure rate demands it."""

from __future__ import annotations

import pytest

from arbora.evals.report import (
    DEDICATED_TOOL_THRESHOLD,
    Report,
    build_report,
)
from arbora.evals.score import FailureKind, TaskScore


def _score(index: int, family: str, kind: FailureKind | None) -> TaskScore:
    return TaskScore(
        task_id=f"{family}-{index}",
        family=family,
        area="graph",
        first_try=kind is None,
        calls=2,
        failure_kind=kind,
        evidence=None if kind is None else 0,
    )


def _report(rows: dict[str, list[FailureKind | None]]) -> Report:
    scores = [
        _score(i, family, kind)
        for family, kinds in rows.items()
        for i, kind in enumerate(kinds)
    ]
    return build_report(
        profile="reference", suite_digest="s" * 64, engine_version="1", scores=scores
    )


@pytest.mark.spec("ARBORA-FLEET-R092.6")
def test_family_below_threshold_twice_is_listed_and_one_miss_is_not() -> None:
    assert DEDICATED_TOOL_THRESHOLD == 0.80
    weak: list[FailureKind | None] = [
        FailureKind.BAD_PARAMS_SHAPE,
        FailureKind.BAD_PARAMS_SHAPE,
        None,
    ]
    first = _report({"eg.graph": weak, "fleet.call": [None, None, None]})
    second = _report({"eg.graph": weak, "fleet.call": [None, None, None]})
    listed = build_report(
        profile="reference",
        suite_digest="s" * 64,
        engine_version="1",
        scores=[_score(i, "eg.graph", k) for i, k in enumerate(weak)]
        + [_score(i, "fleet.call", None) for i in range(3)],
        previous=first,
    )
    assert [c.family for c in listed.dedicated_tool_candidates] == ["eg.graph"]
    candidate = listed.dedicated_tool_candidates[0]
    assert candidate.failures["bad_params_shape"] == 2 and candidate.rate < 0.8
    assert second.dedicated_tool_candidates == []

    # One miss: the family was healthy in the previous run.
    healthy = _report({"eg.graph": [None, None, None]})
    one_miss = build_report(
        profile="reference",
        suite_digest="s" * 64,
        engine_version="1",
        scores=[_score(i, "eg.graph", k) for i, k in enumerate(weak)],
        previous=healthy,
    )
    assert one_miss.dedicated_tool_candidates == []


@pytest.mark.spec("ARBORA-FLEET-R092.6")
def test_a_missing_capability_never_earns_a_dedicated_tool() -> None:
    ghost: list[FailureKind | None] = [FailureKind.HALLUCINATED_CAPABILITY] * 3
    previous = _report({"eg.ghost": ghost})
    current = build_report(
        profile="reference",
        suite_digest="s" * 64,
        engine_version="1",
        scores=[_score(i, "eg.ghost", k) for i, k in enumerate(ghost)],
        previous=previous,
    )
    assert current.dedicated_tool_candidates == []
