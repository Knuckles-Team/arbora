"""One eval run: the harness drives ``queued`` to ``scored`` (ARBORA-FLEET-R094.5)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

from arbora.evals.client import Door, Model, run_task
from arbora.evals.profile import EvalError, Profile
from arbora.evals.replay import score_all, transcripts_digest
from arbora.evals.report import Report, build_report
from arbora.evals.run_machine import RunEvent, RunState, transition
from arbora.evals.score import Universe
from arbora.evals.target import HealthRead, require_sandbox
from arbora.evals.tasks import Suite
from arbora.evals.transcript import Transcript, write_transcript

#: Puts the sandbox back to its seed state between tasks.
Reset = Callable[[], Awaitable[None]]


class EvalRun:
    """The state of one run; every move goes through ``transition``."""

    def __init__(self) -> None:
        self.state = RunState.QUEUED

    def move(self, event: RunEvent) -> RunState:
        self.state = transition(self.state, event)
        return self.state


async def run_suite(
    *,
    suite: Suite,
    profile: Profile,
    health: HealthRead,
    door: Door,
    model: Model,
    reset: Reset,
    universe: Universe,
    engine_version: str,
    record_dir: Path | None = None,
    baseline: Report | None = None,
    previous: Report | None = None,
    run: EvalRun | None = None,
) -> Report:
    """Run every task against the sandbox and score it.

    A typed refusal (``EVAL_TARGET_NOT_SANDBOX``, ``EVAL_ENDPOINT_UNSET``) fails the
    run before any model call that it guards.
    """
    run = run or EvalRun()
    try:
        await require_sandbox(health)
        run.move(RunEvent.START)
    except EvalError:
        run.move(RunEvent.FAIL)
        raise
    transcripts: list[Transcript] = []
    for task in suite.tasks:
        await reset()
        transcript = await run_task(task, door, model, profile, suite.digest)
        transcripts.append(transcript)
        if record_dir is not None:
            write_transcript(record_dir, transcript)
    run.move(RunEvent.SCORE)
    return build_report(
        profile=profile.name,
        suite_digest=suite.digest,
        engine_version=engine_version,
        scores=score_all(suite, transcripts, universe),
        state=run.state.value,
        baseline=baseline,
        previous=previous,
        transcripts_digest=transcripts_digest(transcripts),
    )
