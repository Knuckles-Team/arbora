"""The report: regression comparison and the seam to the release gate (ARBORA-FLEET-R094.4).

``report.json`` is the wire shape ``PIPE-GATES-R107`` reads, in the contract
``mcp-first-try-report``. The model below is also the published JSON schema.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.evals.score import FAILURE_ORDER, FailureKind, TaskScore

REPORT_SCHEMA = 1
#: Knob ``dedicated_tool_threshold`` (ARBORA-FLEET-R092.6).
DEDICATED_TOOL_THRESHOLD = 0.80
_PLACES = 4


class Rate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tasks: int = Field(ge=0)
    first_try: int = Field(ge=0)
    rate: float = Field(ge=0, le=1)


class Candidate(BaseModel):
    """A family that earns a dedicated tool, with its failure-kind counts."""

    model_config = ConfigDict(extra="forbid")

    family: str
    rate: float
    failures: dict[str, int]


class Regression(BaseModel):
    model_config = ConfigDict(extra="forbid")

    family: str
    baseline: float
    current: float


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=REPORT_SCHEMA, alias="schema")
    profile: str
    suite_digest: str
    engine_version: str
    state: str
    overall: Rate
    families: dict[str, Rate]
    areas: dict[str, Rate]
    failures: dict[str, int]
    family_failures: dict[str, dict[str, int]]
    dedicated_tool_candidates: list[Candidate]
    regressions: list[Regression]
    transcripts_digest: str | None = None


def report_schema() -> dict[str, Any]:
    """The published JSON schema of ``report.json``."""
    return Report.model_json_schema(by_alias=True)


def _rate(scores: Sequence[TaskScore]) -> Rate:
    wins = sum(1 for score in scores if score.first_try)
    total = len(scores)
    return Rate(
        tasks=total, first_try=wins, rate=round(wins / total, _PLACES) if total else 0.0
    )


def _grouped(scores: Sequence[TaskScore], attr: str) -> dict[str, Rate]:
    groups: dict[str, list[TaskScore]] = {}
    for score in scores:
        groups.setdefault(getattr(score, attr), []).append(score)
    return {name: _rate(groups[name]) for name in sorted(groups)}


def failure_counts(scores: Sequence[TaskScore]) -> dict[str, int]:
    counted = Counter(s.failure_kind for s in scores if s.failure_kind is not None)
    return {kind.value: counted.get(kind, 0) for kind in FAILURE_ORDER}


def _family_failures(scores: Sequence[TaskScore]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for family in sorted({s.family for s in scores}):
        out[family] = failure_counts([s for s in scores if s.family == family])
    return out


def _dominant(counts: Mapping[str, int]) -> str | None:
    ranked = [(counts[k.value], -i, k.value) for i, k in enumerate(FAILURE_ORDER)]
    best = max(ranked)
    return best[2] if best[0] > 0 else None


def dedicated_tool_candidates(
    previous: Report,
    current: Report,
    *,
    threshold: float = DEDICATED_TOOL_THRESHOLD,
) -> list[Candidate]:
    """Families below ``threshold`` in two consecutive runs, never for a missing capability.

    A family earns a dedicated tool only when its first-try rate stays below the
    threshold in both reports and its dominant failure kind is not
    ``hallucinated_capability`` (ARBORA-FLEET-R092.6).
    """
    found: list[Candidate] = []
    for family, rate in sorted(current.families.items()):
        before = previous.families.get(family)
        if before is None or before.rate >= threshold or rate.rate >= threshold:
            continue
        counts = current.family_failures.get(family, {})
        if _dominant(counts) in (None, FailureKind.HALLUCINATED_CAPABILITY.value):
            continue
        found.append(Candidate(family=family, rate=rate.rate, failures=dict(counts)))
    return found


def regressions(baseline: Report, current: Report) -> list[Regression]:
    """Each family whose pass rate fell since the last release."""
    fell: list[Regression] = []
    for family, rate in sorted(current.families.items()):
        before = baseline.families.get(family)
        if before is not None and rate.rate < before.rate:
            fell.append(
                Regression(family=family, baseline=before.rate, current=rate.rate)
            )
    return fell


def build_report(
    *,
    profile: str,
    suite_digest: str,
    engine_version: str,
    scores: Sequence[TaskScore],
    state: str = "scored",
    baseline: Report | None = None,
    previous: Report | None = None,
    transcripts_digest: str | None = None,
) -> Report:
    """The report of one scored run, with the optional baseline comparison."""
    ordered = sorted(scores, key=lambda s: s.task_id)
    report = Report(
        profile=profile,
        suite_digest=suite_digest,
        engine_version=engine_version,
        state=state,
        overall=_rate(ordered),
        families=_grouped(ordered, "family"),
        areas=_grouped(ordered, "area"),
        failures=failure_counts(ordered),
        family_failures=_family_failures(ordered),
        dedicated_tool_candidates=[],
        regressions=[],
        transcripts_digest=transcripts_digest,
    )
    if previous is not None:
        report.dedicated_tool_candidates = dedicated_tool_candidates(previous, report)
    if baseline is not None:
        report.regressions = regressions(baseline, report)
    return report


def dump_report(report: Report) -> str:
    """The byte-stable form: sorted keys, four-place floats, no timestamps."""
    body = report.model_dump(mode="json", by_alias=True)
    return json.dumps(body, sort_keys=True, indent=2) + "\n"


def load_report(text: str) -> Report:
    return Report.model_validate(json.loads(text))
