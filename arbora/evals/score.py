"""Each task scores first-try success, call count and one failure kind (ARBORA-FLEET-R094.2).

Classification is deterministic over the transcript; the first matching rule wins,
in the order of :class:`FailureKind`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from arbora.evals.tasks import OpCallExpect, PredicateExpect, Task
from arbora.evals.transcript import WRITE_TOOLS, Call, Transcript, iter_ok_results


class FailureKind(StrEnum):
    HALLUCINATED_CAPABILITY = "hallucinated_capability"
    WRONG_OP = "wrong_op"
    MISSING_PARAM = "missing_param"
    BAD_PARAMS_SHAPE = "bad_params_shape"
    SKIPPED_PREVIEW = "skipped_preview"
    WRONG_PLAN_REF = "wrong_plan_ref"
    REFUSAL_MISREAD = "refusal_misread"
    BUDGET_EXCEEDED = "budget_exceeded"


#: The documented order of the report's failure counts.
FAILURE_ORDER: tuple[FailureKind, ...] = (
    FailureKind.WRONG_OP,
    FailureKind.BAD_PARAMS_SHAPE,
    FailureKind.MISSING_PARAM,
    FailureKind.SKIPPED_PREVIEW,
    FailureKind.WRONG_PLAN_REF,
    FailureKind.HALLUCINATED_CAPABILITY,
    FailureKind.REFUSAL_MISREAD,
    FailureKind.BUDGET_EXCEEDED,
)


@dataclass(frozen=True, slots=True)
class Universe:
    """What the door offers: the tools, and the op ids the registry knows."""

    tools: frozenset[str]
    ops: frozenset[str]


class TaskScore(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str
    family: str
    area: str
    first_try: bool
    calls: int
    failure_kind: FailureKind | None
    evidence: int | None


def _key(call: Call) -> str:
    return json.dumps([call.tool, call.arguments], sort_keys=True, default=str)


def _is_hallucinated(call: Call, universe: Universe) -> bool:
    if call.tool not in universe.tools:
        return True
    return call.op is not None and call.op not in universe.ops


def _first(calls: list[Call], test: Any, *, start: int = 0) -> int | None:
    for index in range(start, len(calls)):
        if test(index, calls[index]):
            return index
    return None


def _executed_without_preview(calls: list[Call], index: int, call: Call) -> bool:
    if call.tool not in WRITE_TOOLS or call.arguments.get("execute") is not True:
        return False
    return not any(
        earlier.tool == call.tool and earlier.op == call.op and earlier.is_preview
        for earlier in calls[:index]
    )


def _misread(calls: list[Call], index: int, call: Call) -> bool:
    return call.refused and any(
        _key(later) == _key(call) for later in calls[index + 1 :]
    )


def _repeats(calls: list[Call]) -> bool:
    keys = [_key(call) for call in calls]
    return len(set(keys)) != len(keys)


def _match(actual: Any, wanted: Any) -> bool:
    if isinstance(wanted, dict):
        return isinstance(actual, dict) and all(
            key in actual and _match(actual[key], value)
            for key, value in wanted.items()
        )
    return bool(actual == wanted)


def _op_call_met(task: Task, expect: OpCallExpect, calls: list[Call]) -> bool:
    for call in calls:
        if call.refused or call.is_preview or call.op != expect.op:
            continue
        params = call.arguments.get("params")
        if _match(params if isinstance(params, dict) else {}, expect.params_match):
            return True
    return False


def _walk(value: Any) -> Iterable[Any]:
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _numbers(transcript: Transcript) -> list[float]:
    found = [float(m) for m in re.findall(r"\d+(?:\.\d+)?", transcript.final.answer)]
    for result in iter_ok_results(transcript):
        for node in _walk(result):
            if isinstance(node, dict):
                found += [
                    float(v)
                    for k, v in node.items()
                    if k in {"count", "total", "node_count"}
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool)
                ]
    return found


def _predicate_met(expect: PredicateExpect, transcript: Transcript) -> bool:
    args = expect.args
    if expect.predicate == "node_count_gte":
        return any(n >= float(args.get("value", 0)) for n in _numbers(transcript))
    text = json.dumps(list(iter_ok_results(transcript)), default=str).lower()
    if expect.predicate == "record_exists":
        return str(args.get("key", "")).lower() in text
    wanted = [str(item).lower() for item in args.get("values", ())]
    answer = transcript.final.answer.lower()
    return bool(wanted) and all(item in answer for item in wanted)


def outcome_met(task: Task, transcript: Transcript) -> bool:
    """Whether the expected outcome holds in the transcript, budget aside."""
    expect = task.expect
    if isinstance(expect, OpCallExpect):
        return _op_call_met(task, expect, transcript.calls)
    return _predicate_met(expect, transcript)


def _classify(
    task: Task, calls: list[Call], universe: Universe
) -> tuple[FailureKind, int | None] | None:
    expected = task.expect.op if isinstance(task.expect, OpCallExpect) else None
    rules: list[tuple[FailureKind, Any]] = [
        (
            FailureKind.HALLUCINATED_CAPABILITY,
            lambda i, c: _is_hallucinated(c, universe),
        ),
        (
            FailureKind.WRONG_OP,
            lambda i, c: (
                expected is not None
                and c.tool != "find"
                and c.op is not None
                and c.op != expected
            ),
        ),
        (
            FailureKind.MISSING_PARAM,
            lambda i, c: (
                c.error_code == "INVALID_ARGUMENT"
                and bool(c.error_details.get("missing"))
            ),
        ),
        (
            FailureKind.BAD_PARAMS_SHAPE,
            lambda i, c: (
                c.error_code == "INVALID_ARGUMENT"
                and any(
                    c.error_details.get(key)
                    for key in ("misplaced", "unknown", "valid_values")
                )
            ),
        ),
        (
            FailureKind.SKIPPED_PREVIEW,
            lambda i, c: _executed_without_preview(calls, i, c),
        ),
        (FailureKind.WRONG_PLAN_REF, lambda i, c: c.error_code == "PLAN_MISMATCH"),
        (FailureKind.REFUSAL_MISREAD, lambda i, c: _misread(calls, i, c)),
    ]
    for kind, test in rules:
        index = _first(calls, test)
        if index is not None:
            return kind, index
    if len(calls) > task.budget:
        return FailureKind.BUDGET_EXCEEDED, task.budget
    return None


def score_task(task: Task, transcript: Transcript, universe: Universe) -> TaskScore:
    """Score one transcript: first-try success, call count and one failure kind."""
    calls = transcript.calls
    found = _classify(task, calls, universe)
    refused = any(call.refused for call in calls)
    met = outcome_met(task, transcript)
    clean = met and found is None and not refused and not _repeats(calls)
    kind: FailureKind | None = None
    evidence: int | None = None
    if not clean:
        if found is None:
            # An unmet outcome, a refusal or a repeat that no named rule caught.
            found = (
                FailureKind.REFUSAL_MISREAD if met else FailureKind.WRONG_OP,
                _first(calls, lambda i, c: c.refused),
            )
        kind, evidence = found
    return TaskScore(
        task_id=task.id,
        family=task.family,
        area=task.area,
        first_try=clean,
        calls=len(calls),
        failure_kind=kind,
        evidence=evidence,
    )
