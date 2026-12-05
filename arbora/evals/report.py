"""The first-try report and the seam to the release gate (ARBORA-FLEET-R094.4, R092.6).

The pydantic model below is also the published JSON schema. The report is
deterministic: keys sorted, no timestamps in the scored fields, floats rounded to
four places, so a replay writes the same bytes.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.evals.run_machine import RunState
from arbora.evals.score import FailureKind, TaskScore

REPORT_SCHEMA = "mcp-first-try-report/1"
#: The knob ``dedicated_tool_threshold`` (ARBORA-FLEET-R092.6).
DEDICATED_TOOL_THRESHOLD = 0.80
DEDICATED_TOOL_NOT_EARNED = "DEDICATED_TOOL_NOT_EARNED"


class Rate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    passed: int = Field(ge=0)
    total: int = Field(ge=0)
    rate: float = Field(ge=0.0, le=1.0)


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    family: str
    rate: float
    failures: dict[str, int]


class Regression(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    family: str
    baseline: float
    current: float


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    schema_id: str = Field(alias="schema")
    profile: str
    suite_digest: str
    engine_version: str
    overall: Rate
    families: dict[str, Rate]
    areas: dict[str, Rate]
    failures: dict[str, int]
    dedicated_tool_candidates: list[Candidate]
    state: str
    regressions: list[Regression] | None = None
    tasks: list[TaskScore]


class DedicatedToolRefused(ValueError):
    code = DEDICATED_TOOL_NOT_EARNED

    def __init__(self, family: str) -> None:
        self.family = family
        super().__init__(
            f"{DEDICATED_TOOL_NOT_EARNED}: {family} has no candidate entry"
        )


def report_schema() -> dict[str, Any]:
    """The published JSON schema of the report."""
    return Report.model_json_schema(by_alias=True)


def _rate(passed: int, total: int) -> Rate:
    return Rate(
        passed=passed, total=total, rate=round(passed / total, 4) if total else 0.0
    )


def _group(scores: Sequence[TaskScore], key: str) -> dict[str, Rate]:
    totals: Counter[str] = Counter()
    passed: Counter[str] = Counter()
    for score in scores:
        name = str(getattr(score, key))
        totals[name] += 1
        passed[name] += int(score.first_try)
    return {name: _rate(passed[name], totals[name]) for name in sorted(totals)}


def _family_failures(scores: Sequence[TaskScore], family: str) -> dict[str, int]:
    counts = Counter(
        s.failure_kind.value for s in scores if s.family == family and s.failure_kind
    )
    return dict(sorted(counts.items()))


def dedicated_tool_candidates(
    previous: Report,
    current: Report,
    *,
    threshold: float = DEDICATED_TOOL_THRESHOLD,
) -> list[Candidate]:
    """Families below ``threshold`` in two consecutive runs, dominant failure a real capability.

    A single miss lists nothing, and a family whose failures are mostly
    ``hallucinated_capability`` (a capability that does not exist) is not listed.
    """
    found: list[Candidate] = []
    for family, rate in sorted(current.families.items()):
        before = previous.families.get(family)
        if before is None or before.rate >= threshold or rate.rate >= threshold:
            continue
        failures = _family_failures(current.tasks, family)
        if failures:
            dominant = max(failures.items(), key=lambda item: (item[1], item[0]))[0]
            if dominant == FailureKind.HALLUCINATED_CAPABILITY.value:
                continue
        found.append(Candidate(family=family, rate=rate.rate, failures=failures))
    return found


def require_candidate(family: str, report: Report) -> None:
    """Refuse a new top-level tool for ``family`` unless the report names it."""
    if family not in {c.family for c in report.dedicated_tool_candidates}:
        raise DedicatedToolRefused(family)


def regressions(baseline: Report, current: Report) -> list[Regression]:
    return [
        Regression(
            family=family, baseline=before.rate, current=current.families[family].rate
        )
        for family, before in sorted(baseline.families.items())
        if family in current.families and current.families[family].rate < before.rate
    ]


def build_report(
    scores: Sequence[TaskScore],
    *,
    profile: str,
    suite_digest: str,
    engine_version: str,
    baseline: Report | None = None,
    state: RunState = RunState.SCORED,
) -> Report:
    """The report of one scored run; ``baseline`` is the last release's report."""
    ordered = sorted(scores, key=lambda s: s.task)
    failures = {kind.value: 0 for kind in FailureKind}
    for score in ordered:
        if score.failure_kind is not None:
            failures[score.failure_kind.value] += 1
    base = Report(
        schema=REPORT_SCHEMA,
        profile=profile,
        suite_digest=suite_digest,
        engine_version=engine_version,
        overall=_rate(sum(s.first_try for s in ordered), len(ordered)),
        families=_group(ordered, "family"),
        areas=_group(ordered, "area"),
        failures=dict(sorted(failures.items())),
        dedicated_tool_candidates=[],
        state=state.value,
        regressions=None,
        tasks=list(ordered),
    )
    if baseline is None:
        return base
    return base.model_copy(
        update={
            "regressions": regressions(baseline, base),
            "dedicated_tool_candidates": dedicated_tool_candidates(baseline, base),
        }
    )


def render_report(report: Report) -> bytes:
    """The byte-stable JSON of a report."""
    body: Mapping[str, Any] = report.model_dump(mode="json", by_alias=True)
    return (json.dumps(body, sort_keys=True, indent=2) + "\n").encode("utf-8")
