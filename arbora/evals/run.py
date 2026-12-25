"""Drive one eval run through the run machine (ARBORA-FLEET-R094.1, R094.5)."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arbora.evals.client import Door, Model, run_task
from arbora.evals.profile import EvalEndpointUnset, Profile, resolve_endpoint
from arbora.evals.replay import record_transcript
from arbora.evals.report import Report, build_report
from arbora.evals.run_machine import RunEvent, RunState, transition
from arbora.evals.score import score_task
from arbora.evals.target import EvalTargetRefused, require_arbora_city
from arbora.evals.tasks import Suite


@dataclass
class EvalRun:
    """The run: ``state`` is written only by :meth:`fire`."""

    state: RunState = RunState.QUEUED
    refusal: str | None = None
    report: Report | None = None

    def fire(self, event: RunEvent) -> None:
        self.state = transition(self.state, event)


async def run_suite(
    profile: Profile,
    suite: Suite,
    *,
    read_health: Callable[[], Mapping[str, Any]],
    make_door: Callable[[], Door],
    make_model: Callable[[Profile, str], Model],
    known_ops: Collection[str],
    engine_version: str,
    environ: Mapping[str, str] | None = None,
    record_dir: Path | None = None,
    baseline: Report | None = None,
) -> EvalRun:
    """Guard the target, resolve the endpoint, run every task, score.

    The arbora-city guard runs before the endpoint is read and before any model call.
    """
    run = EvalRun()
    try:
        require_arbora_city(read_health)
        endpoint = resolve_endpoint(profile, environ)
    except (EvalTargetRefused, EvalEndpointUnset) as refusal:
        run.refusal = refusal.code
        run.fire(RunEvent.REFUSE)
        return run
    run.fire(RunEvent.START)
    door, model = make_door(), make_model(profile, endpoint)
    scores = []
    for task in suite.tasks:
        transcript, outputs = await run_task(task, profile, model, door)
        scores.append(score_task(task, transcript, known_ops))
        if record_dir is not None:
            record_transcript(
                record_dir,
                task=task.id,
                profile=profile.name,
                seed=profile.seed,
                suite_digest=suite.digest,
                engine_version=engine_version,
                transcript=transcript,
                model_outputs=outputs,
            )
    run.fire(RunEvent.SCORE)
    run.report = build_report(
        scores,
        profile=profile.name,
        suite_digest=suite.digest,
        engine_version=engine_version,
        baseline=baseline,
        state=run.state,
    )
    return run
