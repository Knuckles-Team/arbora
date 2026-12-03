"""A recorded transcript replays to a byte-identical report (ARBORA-FLEET-R094.3).

``replay_report`` re-scores recorded transcripts with no model and no sandbox. It
shares the scorer with the run path. A transcript whose suite digest differs from
the current suite is refused with ``EVAL_TRANSCRIPT_STALE``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from arbora.evals.profile import EvalError
from arbora.evals.report import Report, build_report
from arbora.evals.score import TaskScore, Universe, score_task
from arbora.evals.tasks import Suite
from arbora.evals.transcript import Transcript, read_directory


class EvalTranscriptStale(EvalError):
    code = "EVAL_TRANSCRIPT_STALE"

    def __init__(self, recorded: str, current: str) -> None:
        super().__init__(f"recorded={recorded} current={current}")
        self.recorded = recorded
        self.current = current


def transcripts_digest(transcripts: Sequence[Transcript]) -> str:
    """A digest over the recorded transcripts, naming the set a report was scored from."""
    digest = hashlib.sha256()
    for transcript in sorted(transcripts, key=lambda t: t.task_id):
        body = transcript.model_dump(mode="json")
        digest.update(json.dumps(body, sort_keys=True).encode())
    return digest.hexdigest()


def score_all(
    suite: Suite, transcripts: Sequence[Transcript], universe: Universe
) -> list[TaskScore]:
    """The scorer both the run path and the replay path call."""
    by_task = {t.task_id: t for t in transcripts}
    scores: list[TaskScore] = []
    for task in suite.tasks:
        transcript = by_task.get(task.id)
        if transcript is None:
            continue
        scores.append(score_task(task, transcript, universe))
    return scores


def replay_report(
    directory: Path,
    suite: Suite,
    universe: Universe,
    *,
    engine_version: str,
    baseline: Report | None = None,
    previous: Report | None = None,
) -> Report:
    """Re-score ``directory`` against the current suite, with no model call."""
    transcripts = read_directory(directory)
    for transcript in transcripts:
        if transcript.suite_digest != suite.digest:
            raise EvalTranscriptStale(transcript.suite_digest, suite.digest)
    profiles = {t.profile for t in transcripts}
    profile = next(iter(profiles)) if len(profiles) == 1 else "mixed"
    return build_report(
        profile=profile,
        suite_digest=suite.digest,
        engine_version=engine_version,
        scores=score_all(suite, transcripts, universe),
        baseline=baseline,
        previous=previous,
        transcripts_digest=transcripts_digest(transcripts),
    )
