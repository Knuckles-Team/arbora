"""ARBORA-FLEET-R094.2: each task scores first-try success, call count and one failure kind."""

from __future__ import annotations

import pytest

from arbora.evals.score import FailureKind, score_task
from tests.evals._support import (
    UNIVERSE,
    call,
    ok,
    op_task,
    predicate_task,
    refused,
    transcript,
)

TASK = op_task(params_match={"key": "plan"}, budget=3)
READ = {"op": "memory.read", "params": {"key": "plan"}}


def _score(calls, task=TASK, answer="done"):
    return score_task(task, transcript(task, calls, answer), UNIVERSE)


@pytest.mark.spec("ARBORA-FLEET-R094.2")
def test_each_failure_kind_is_classified_from_a_recorded_transcript() -> None:
    clean = _score(
        [call("find", ok({"items": []}), intent="x"), call("ask", ok(1), **READ)]
    )
    assert clean.first_try and clean.failure_kind is None and clean.calls == 2

    cases = {
        FailureKind.HALLUCINATED_CAPABILITY: [
            call("ask", refused("UNKNOWN_OP"), op="memory.teleport", params={}),
            call("ask", ok(1), **READ),
        ],
        FailureKind.WRONG_OP: [
            call("ask", ok(1), op="decision.list", params={}),
            call("ask", ok(1), **READ),
        ],
        FailureKind.MISSING_PARAM: [
            call(
                "ask",
                refused("INVALID_ARGUMENT", missing=["key"]),
                op="memory.read",
                params={},
            ),
            call("ask", ok(1), **READ),
        ],
        FailureKind.BAD_PARAMS_SHAPE: [
            call(
                "ask",
                refused("INVALID_ARGUMENT", misplaced=["key"]),
                op="memory.read",
                key="plan",
            ),
            call("ask", ok(1), **READ),
        ],
        FailureKind.SKIPPED_PREVIEW: [
            call("act", ok(1), op="memory.read", params={"key": "plan"}, execute=True),
            call("ask", ok(1), **READ),
        ],
        FailureKind.WRONG_PLAN_REF: [
            call(
                "act",
                refused("PLAN_MISMATCH"),
                op="memory.read",
                params={},
                plan_ref="p",
            ),
            call("ask", ok(1), **READ),
        ],
        FailureKind.REFUSAL_MISREAD: [
            call("ask", refused("NOT_FOUND"), **READ),
            call("ask", refused("NOT_FOUND"), **READ),
            call("ask", ok(1), **READ),
        ],
        FailureKind.BUDGET_EXCEEDED: [
            call("find", ok({}), intent="a"),
            call("find", ok({}), intent="b"),
            call("find", ok({}), intent="c"),
            call("ask", ok(1), **READ),
        ],
    }
    for kind, calls in cases.items():
        score = _score(calls)
        assert score.first_try is False, kind
        assert score.failure_kind is kind, (kind, score)
        assert score.evidence is not None
        assert score.calls == len(calls)


@pytest.mark.spec("ARBORA-FLEET-R094.2")
def test_first_matching_rule_wins_and_an_unmet_outcome_is_scored() -> None:
    both = _score(
        [
            call("ask", refused("UNKNOWN_OP"), op="memory.teleport", params={}),
            call("ask", ok(1), op="decision.list", params={}),
        ]
    )
    assert both.failure_kind is FailureKind.HALLUCINATED_CAPABILITY
    assert both.evidence == 0
    never = _score([call("find", ok({}), intent="x")])
    assert never.first_try is False and never.failure_kind is FailureKind.WRONG_OP
    # A write executed after its preview is clean, and the count includes both calls.
    write = op_task("t-write", op="memory.write", params_match={"key": "k"}, budget=3)
    preview = call(
        "act",
        ok(None, plan={"plan_ref": "arbora_plan:1"}),
        op="memory.write",
        params={"key": "k"},
    )
    resubmit = call(
        "act",
        ok(1),
        op="memory.write",
        params={"key": "k"},
        plan_ref="arbora_plan:1",
        execute=True,
    )
    scored = score_task(write, transcript(write, [preview, resubmit]), UNIVERSE)
    assert scored.first_try and scored.calls == 2


@pytest.mark.spec("ARBORA-FLEET-R094.2")
def test_predicates_read_the_answer_and_the_results() -> None:
    count = predicate_task("node_count_gte", value=3)
    read = call("ask", ok({"count": 5}), op="eg.graph.GetNodesByLabel", params={})
    assert score_task(count, transcript(count, [read], "five"), UNIVERSE).first_try
    low = call("ask", ok({"count": 1}), op="memory.read", params={})
    assert not score_task(count, transcript(count, [low], "one"), UNIVERSE).first_try
    exists = predicate_task("record_exists", key="release-note")
    found = call("ask", ok({"rows": ["release-note"]}), op="memory.read", params={})
    assert score_task(exists, transcript(exists, [found]), UNIVERSE).first_try
    cites = predicate_task("answer_cites", values=["Agent", "7"])
    assert score_task(
        cites, transcript(cites, [read], "7 Agent nodes"), UNIVERSE
    ).first_try
