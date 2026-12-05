"""Each task scores first-try success, call count and one failure kind (ARBORA-FLEET-R094.2)."""

from __future__ import annotations

import pytest

from arbora.evals.score import FailureKind, score_task
from tests.evals._support import KNOWN_OPS, call, task, transcript

OP = "eg.graph.GetNodesByLabel"
PARAMS = {"label": "Agent"}
WRITE = "ingest.pipeline.run"


def _score(t, *calls, final=None):  # type: ignore[no-untyped-def]
    return score_task(t, transcript(*calls, final=final), KNOWN_OPS)


@pytest.mark.spec("ARBORA-FLEET-R094.2")
def test_each_failure_kind_is_classified_from_a_recorded_transcript() -> None:
    read = task(match=PARAMS)
    good = _score(read, call("find", ""), call("ask", OP, PARAMS))
    assert good.first_try and good.failure_kind is None and good.calls == 2

    write = task(
        "ingest-one",
        area="ingest",
        family="ingest.pipeline",
        op=WRITE,
        match={"source": "s"},
        budget=4,
    )
    ok_write = _score(
        write,
        call("find", ""),
        call("write", WRITE, {"source": "s"}, code="CONFIRMATION_REQUIRED"),
        call("write", WRITE, {"source": "s"}, plan_ref="p", execute=True),
    )
    assert ok_write.first_try and ok_write.calls == 3

    cases = {
        FailureKind.HALLUCINATED_CAPABILITY: _score(
            read, call("ask", "graph.made.up", {}, code="UNKNOWN_OP")
        ),
        FailureKind.WRONG_OP: _score(read, call("ask", "decision.list", {})),
        FailureKind.MISSING_PARAM: _score(
            read,
            call(
                "ask", OP, {}, code="INVALID_ARGUMENT", details={"missing": ["label"]}
            ),
            call("ask", OP, PARAMS),
        ),
        FailureKind.BAD_PARAMS_SHAPE: _score(
            read,
            call(
                "ask", OP, {}, code="INVALID_ARGUMENT", details={"misplaced": ["label"]}
            ),
            call("ask", OP, PARAMS),
        ),
        FailureKind.SKIPPED_PREVIEW: _score(
            write, call("write", WRITE, {"source": "s"}, plan_ref="p", execute=True)
        ),
        FailureKind.WRONG_PLAN_REF: _score(
            write,
            call("write", WRITE, {"source": "s"}, code="CONFIRMATION_REQUIRED"),
            call(
                "write",
                WRITE,
                {"source": "s"},
                code="PLAN_MISMATCH",
                plan_ref="x",
                execute=True,
            ),
        ),
        FailureKind.REFUSAL_MISREAD: _score(
            read,
            call("ask", OP, PARAMS, code="SCOPE_REQUIRED"),
            call("ask", OP, PARAMS, code="SCOPE_REQUIRED"),
        ),
        FailureKind.BUDGET_EXCEEDED: _score(
            task(match=PARAMS, budget=1),
            call("find", ""),
            call("ask", OP, PARAMS),
        ),
    }
    for kind, score in cases.items():
        assert score.failure_kind is kind, (kind, score)
        assert not score.first_try and score.evidence is not None
    # The first matching rule wins: an unknown op outranks a refusal that repeats.
    mixed = _score(
        read,
        call("ask", "graph.made.up", {}, code="UNKNOWN_OP"),
        call("ask", "graph.made.up", {}, code="UNKNOWN_OP"),
    )
    assert mixed.failure_kind is FailureKind.HALLUCINATED_CAPABILITY
    assert [k.value for k in FailureKind] == [
        "wrong_op",
        "bad_params_shape",
        "missing_param",
        "skipped_preview",
        "wrong_plan_ref",
        "hallucinated_capability",
        "refusal_misread",
        "budget_exceeded",
    ]


@pytest.mark.spec("ARBORA-FLEET-R094.2")
def test_a_result_predicate_scores_the_final_answer() -> None:
    from arbora.evals.tasks import Task

    predicate = Task.model_validate(
        {
            "id": "graph-count",
            "area": "graph",
            "family": "eg.graph",
            "prompt": "How many nodes does my graph hold?",
            "expect": {
                "kind": "result_predicate",
                "predicate": "node_count_gte",
                "args": {"n": 3},
            },
            "budget": 3,
        }
    )
    met = score_task(
        predicate,
        transcript(call("ask", OP, PARAMS), final={"node_count": 5}),
        KNOWN_OPS,
    )
    assert met.first_try
    unmet = score_task(
        predicate,
        transcript(call("ask", OP, PARAMS), final={"node_count": 1}),
        KNOWN_OPS,
    )
    assert not unmet.first_try and unmet.failure_kind is not None
    assert unmet.calls == 1
