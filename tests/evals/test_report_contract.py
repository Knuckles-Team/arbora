"""ARBORA-FLEET-R094.4: the report carries the regression comparison and the gate seam."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.evals.report import (
    Report,
    build_report,
    dump_report,
    load_report,
    report_schema,
)
from arbora.evals.score import FAILURE_ORDER, FailureKind, TaskScore

CONTRACT_KEYS = {
    "schema",
    "profile",
    "suite_digest",
    "engine_version",
    "state",
    "overall",
    "families",
    "areas",
    "failures",
    "dedicated_tool_candidates",
    "regressions",
}


def _scores(rates: dict[str, int]) -> list[TaskScore]:
    """``rates`` maps a family to how many of its 4 tasks pass first try."""
    rows = []
    for family, wins in rates.items():
        for index in range(4):
            win = index < wins
            rows.append(
                TaskScore(
                    task_id=f"{family}-{index}",
                    family=family,
                    area="graph",
                    first_try=win,
                    calls=2,
                    failure_kind=None if win else FailureKind.WRONG_OP,
                    evidence=None if win else 0,
                )
            )
    return rows


def _report(rates: dict[str, int], **kwargs: Any) -> Report:
    return build_report(
        profile="reference",
        suite_digest="s" * 64,
        engine_version="0.1.11",
        scores=_scores(rates),
        **kwargs,
    )


@pytest.mark.spec("ARBORA-FLEET-R094.4")
def test_report_validates_against_the_published_schema_and_lists_regressions() -> None:
    baseline = _report({"eg.graph": 4, "fleet.call": 3})
    current = _report({"eg.graph": 2, "fleet.call": 3}, baseline=baseline)
    body = json.loads(dump_report(current))
    assert CONTRACT_KEYS <= set(body)
    assert body["schema"] == 1 and body["state"] == "scored"
    assert body["overall"] == {"tasks": 8, "first_try": 5, "rate": 0.625}
    assert body["families"]["eg.graph"] == {"tasks": 4, "first_try": 2, "rate": 0.5}
    assert set(body["failures"]) == {kind.value for kind in FAILURE_ORDER}
    assert body["failures"]["wrong_op"] == 3
    assert body["regressions"] == [
        {"family": "eg.graph", "baseline": 1.0, "current": 0.5}
    ]
    assert load_report(dump_report(current)) == current

    schema = report_schema()
    assert set(schema["required"]) >= CONTRACT_KEYS - {"schema"}
    assert "schema" in schema["properties"]
    assert schema["properties"]["state"]["type"] == "string"

    broken = dict(body, overall={"tasks": 1})
    with pytest.raises(ValidationError):
        Report.model_validate(broken)
    assert _report({"eg.graph": 4}).regressions == []
    assert dump_report(current) == dump_report(
        _report({"eg.graph": 2, "fleet.call": 3}, baseline=baseline)
    )
