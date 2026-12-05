"""The report carries the regression comparison and the seam to the release gate (ARBORA-FLEET-R094.4)."""

from __future__ import annotations

import json

import jsonschema
import pytest

from arbora.evals.report import (
    REPORT_SCHEMA,
    build_report,
    render_report,
    report_schema,
)
from arbora.evals.score import score_task
from tests.evals._support import KNOWN_OPS, call, task, transcript

OP = "eg.graph.GetNodesByLabel"


def _report(*, graph_ok: bool, baseline=None):  # type: ignore[no-untyped-def]
    graph = task("graph-a", match={"label": "A"})
    decisions = task(
        "dec-a", op="decision.list", family="decision.list", area="decisions"
    )
    scores = [
        score_task(
            graph,
            transcript(call("ask", OP, {"label": "A" if graph_ok else "B"})),
            KNOWN_OPS,
        ),
        score_task(decisions, transcript(call("ask", "decision.list", {})), KNOWN_OPS),
    ]
    return build_report(
        scores,
        profile="reference",
        suite_digest="sha256:" + "1" * 64,
        engine_version="9.9",
        baseline=baseline,
    )


@pytest.mark.spec("ARBORA-FLEET-R094.4")
def test_report_validates_against_the_published_schema_and_lists_regressions() -> None:
    baseline = _report(graph_ok=True)
    current = _report(graph_ok=False, baseline=baseline)
    body = json.loads(render_report(current))
    jsonschema.validate(body, report_schema())
    assert body["schema"] == REPORT_SCHEMA and body["state"] == "scored"
    assert set(body) >= {
        "schema",
        "profile",
        "suite_digest",
        "engine_version",
        "overall",
        "families",
        "areas",
        "failures",
        "dedicated_tool_candidates",
        "state",
        "regressions",
    }
    assert body["overall"] == {"passed": 1, "total": 2, "rate": 0.5}
    assert body["regressions"] == [
        {"family": "eg.graph", "baseline": 1.0, "current": 0.0}
    ]
    assert body["areas"]["decisions"]["rate"] == 1.0
    assert body["failures"]["wrong_op"] == 1 and len(body["failures"]) == 8
    unbased = json.loads(render_report(baseline))
    assert unbased["regressions"] is None
    jsonschema.validate(unbased, report_schema())
