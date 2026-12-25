"""Record transcripts and replay them to a byte-identical report (ARBORA-FLEET-R094.3)."""

from __future__ import annotations

import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

from arbora.evals.report import Report, build_report, render_report
from arbora.evals.run_machine import RunState
from arbora.evals.score import Call, Transcript, score_task
from arbora.evals.tasks import Suite

EVAL_TRANSCRIPT_STALE = "EVAL_TRANSCRIPT_STALE"
SUFFIX = ".jsonl"


class EvalTranscriptStale(ValueError):
    code = EVAL_TRANSCRIPT_STALE

    def __init__(self, recorded: str, current: str) -> None:
        self.recorded, self.current = recorded, current
        super().__init__(
            f"{EVAL_TRANSCRIPT_STALE}: recorded suite {recorded}, current suite {current}"
        )


def record_transcript(
    directory: Path,
    *,
    task: str,
    profile: str,
    seed: int,
    suite_digest: str,
    engine_version: str,
    transcript: Transcript,
    model_outputs: list[str] | None = None,
) -> Path:
    """Store one task transcript as JSON lines: header, calls, model outputs, final."""
    directory.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = [
        {
            "kind": "header",
            "task": task,
            "profile": profile,
            "seed": seed,
            "suite_digest": suite_digest,
            "engine_version": engine_version,
        }
    ]
    rows += [{"kind": "call", **c.model_dump(mode="json")} for c in transcript.calls]
    rows += [{"kind": "model", "output": text} for text in model_outputs or ()]
    rows.append({"kind": "final", "answer": transcript.final})
    path = directory / f"{task}{SUFFIX}"
    path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def read_transcript(path: Path) -> tuple[dict[str, Any], Transcript]:
    header: dict[str, Any] = {}
    calls: list[Call] = []
    final: Any = None
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        kind = row.pop("kind")
        if kind == "header":
            header = row
        elif kind == "call":
            calls.append(Call.model_validate(row))
        elif kind == "final":
            final = row.get("answer")
    return header, Transcript(calls=tuple(calls), final=final)


def replay_report(
    directory: Path,
    suite: Suite,
    known_ops: Collection[str],
    *,
    baseline: Report | None = None,
) -> Report:
    """Re-score the recorded transcripts with no model and no arbora-city."""
    by_id = {task.id: task for task in suite.tasks}
    scores = []
    profile = engine = ""
    for path in sorted(directory.glob(f"*{SUFFIX}")):
        header, transcript = read_transcript(path)
        if header.get("suite_digest") != suite.digest:
            raise EvalTranscriptStale(str(header.get("suite_digest")), suite.digest)
        task = by_id.get(str(header.get("task")))
        if task is None:
            raise EvalTranscriptStale(str(header.get("suite_digest")), suite.digest)
        profile, engine = str(header["profile"]), str(header["engine_version"])
        scores.append(score_task(task, transcript, known_ops))
    return build_report(
        scores,
        profile=profile,
        suite_digest=suite.digest,
        engine_version=engine,
        baseline=baseline,
        state=RunState.SCORED,
    )


def replay_bytes(
    directory: Path,
    suite: Suite,
    known_ops: Collection[str],
    *,
    baseline: Report | None = None,
) -> bytes:
    return render_report(replay_report(directory, suite, known_ops, baseline=baseline))
