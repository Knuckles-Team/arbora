"""A recorded transcript replays to a byte-identical report (ARBORA-FLEET-R094.3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.evals.replay import EvalTranscriptStale, record_transcript, replay_bytes
from arbora.evals.report import build_report, render_report
from arbora.evals.score import score_task
from arbora.evals.tasks import Suite, suite_digest
from tests.evals._support import KNOWN_OPS, call, task, transcript

OP = "eg.graph.GetNodesByLabel"


def _suite() -> Suite:
    tasks = (
        task("graph-a", match={"label": "A"}),
        task("graph-b", op="decision.list", family="decision.list", area="decisions"),
    )
    return Suite(tasks=tasks, digest=suite_digest(tasks))


def _record(directory: Path, suite: Suite) -> bytes:
    transcripts = {
        "graph-a": transcript(call("find", ""), call("ask", OP, {"label": "A"})),
        "graph-b": transcript(call("ask", OP, {})),
    }
    scores = []
    for item in suite.tasks:
        recorded = transcripts[item.id]
        record_transcript(
            directory,
            task=item.id,
            profile="reference",
            seed=0,
            suite_digest=suite.digest,
            engine_version="1.2.3",
            transcript=recorded,
            model_outputs=["Action()"],
        )
        scores.append(score_task(item, recorded, KNOWN_OPS))
    return render_report(
        build_report(
            scores,
            profile="reference",
            suite_digest=suite.digest,
            engine_version="1.2.3",
        )
    )


@pytest.mark.spec("ARBORA-FLEET-R094.3")
def test_replay_is_byte_identical_and_a_stale_suite_is_refused(tmp_path: Path) -> None:
    suite = _suite()
    live = _record(tmp_path, suite)
    assert replay_bytes(tmp_path, suite, KNOWN_OPS) == live
    assert replay_bytes(tmp_path, suite, KNOWN_OPS) == live
    assert b"timestamp" not in live and live.endswith(b"\n")
    changed = Suite(tasks=suite.tasks[:1], digest=suite_digest(suite.tasks[:1]))
    with pytest.raises(EvalTranscriptStale) as raised:
        replay_bytes(tmp_path, changed, KNOWN_OPS)
    assert raised.value.code == "EVAL_TRANSCRIPT_STALE"
    assert (
        raised.value.recorded == suite.digest and raised.value.current == changed.digest
    )
    assert suite.digest in str(raised.value) and changed.digest in str(raised.value)
