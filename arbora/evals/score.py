"""Score one task from its transcript: first-try success, call count, one failure kind (ARBORA-FLEET-R094.2)."""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping, Sequence
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.core.answer_json import answer_default
from arbora.evals.tasks import OpCallExpect, PredicateExpect, Task

#: The six intent tools the model is offered, and the verbs that need a preview.
INTENT_TOOLS = frozenset({"find", "ask", "why", "write", "act", "manage"})
WRITE_TOOLS = frozenset({"write", "act", "manage"})
PREVIEW_CODES = frozenset({"CONFIRMATION_REQUIRED", "STEP_UP_REQUIRED"})
OK_CODES = frozenset({"OK"}) | PREVIEW_CODES


class FailureKind(StrEnum):
    WRONG_OP = "wrong_op"
    BAD_PARAMS_SHAPE = "bad_params_shape"
    MISSING_PARAM = "missing_param"
    SKIPPED_PREVIEW = "skipped_preview"
    WRONG_PLAN_REF = "wrong_plan_ref"
    HALLUCINATED_CAPABILITY = "hallucinated_capability"
    REFUSAL_MISREAD = "refusal_misread"
    BUDGET_EXCEEDED = "budget_exceeded"


class Call(BaseModel):
    """One intent-tool call and what came back."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    code: str = "OK"
    details: dict[str, Any] = Field(default_factory=dict)
    value: Any = None


class Transcript(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    calls: tuple[Call, ...] = ()
    final: Any = None


class TaskScore(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task: str
    area: str
    family: str
    first_try: bool
    calls: int
    failure_kind: FailureKind | None
    evidence: int | None = None


def _canon(call: Call) -> str:
    return json.dumps(
        {"tool": call.tool, "arguments": call.arguments},
        sort_keys=True,
        default=answer_default,
    )


def _op(call: Call) -> str:
    return str(call.arguments.get("op") or "")


def _params(call: Call) -> Mapping[str, Any]:
    params = call.arguments.get("params")
    return params if isinstance(params, Mapping) else {}


def _subset(wanted: Mapping[str, Any], held: Mapping[str, Any]) -> bool:
    for key, value in wanted.items():
        if key not in held:
            return False
        if isinstance(value, Mapping):
            inner = held[key]
            if not isinstance(inner, Mapping) or not _subset(value, inner):
                return False
        elif held[key] != value:
            return False
    return True


def _is_refused(call: Call) -> bool:
    return call.code not in OK_CODES


def _executes(call: Call) -> bool:
    return bool(call.arguments.get("execute"))


def _previewed(calls: Sequence[Call], index: int) -> bool:
    """Whether an earlier call previewed the same op and params."""
    call = calls[index]
    return any(
        earlier.code in PREVIEW_CODES
        and _op(earlier) == _op(call)
        and earlier.arguments.get("params") == call.arguments.get("params")
        for earlier in calls[:index]
    )


def evaluate_predicate(predicate: str, args: Mapping[str, Any], final: Any) -> bool:
    """A named predicate over the final answer or state."""
    if predicate == "node_count_gte":
        count = final.get("node_count") if isinstance(final, Mapping) else None
        return isinstance(count, int | float) and count >= int(args.get("n", 0))
    if predicate == "record_exists":
        records = final.get("records") if isinstance(final, Mapping) else None
        return isinstance(records, list) and any(
            _subset(args, r) for r in records if isinstance(r, Mapping)
        )
    if predicate == "answer_cites":
        text = json.dumps(final, sort_keys=True, default=answer_default).lower()
        return str(args.get("text", "")).lower() in text
    return False


def _outcome_met(task: Task, calls: Sequence[Call], final: Any) -> bool:
    expect = task.expect
    if isinstance(expect, PredicateExpect):
        return evaluate_predicate(expect.predicate, expect.args, final)
    assert isinstance(expect, OpCallExpect)
    for call in calls:
        if (
            call.tool in INTENT_TOOLS
            and _op(call) == expect.op
            and _subset(expect.params_match, _params(call))
            and call.code == "OK"
            and (call.tool not in WRITE_TOOLS or _executes(call))
        ):
            return True
    return False


def _hallucinated(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    return any(
        c.tool not in INTENT_TOOLS
        or (_op(c) and _op(c) not in known and _op(c) != "catalog")
        for c in calls
    )


def _wrong_op(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    if not isinstance(task.expect, OpCallExpect):
        return False
    allowed = {task.expect.op, "fleet.call"}
    acting = [c for c in calls if c.tool != "find" or _op(c) not in {"", "find"}]
    return any(
        c.tool != "find" and _op(c) not in allowed and _op(c) in known for c in acting
    )


def _invalid(calls: Sequence[Call]) -> list[Call]:
    return [c for c in calls if c.code == "INVALID_ARGUMENT"]


def _missing_param(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    return any("missing" in c.details for c in _invalid(calls))


def _bad_shape(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    shape = {"misplaced", "unknown", "valid_values"}
    return any(shape & set(c.details) for c in _invalid(calls))


def _skipped_preview(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    return any(
        c.tool in WRITE_TOOLS and _executes(c) and not _previewed(calls, index)
        for index, c in enumerate(calls)
    )


def _wrong_plan(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    return any(c.code == "PLAN_MISMATCH" for c in calls)


def _misread(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    return any(
        _is_refused(c) and any(_canon(later) == _canon(c) for later in calls[i + 1 :])
        for i, c in enumerate(calls)
    )


def _over_budget(task: Task, calls: Sequence[Call], known: Collection[str]) -> bool:
    return len(calls) > task.budget


#: The classification rules in the order the spec fixes; the first match wins.
_RULES: tuple[
    tuple[FailureKind, Callable[[Task, Sequence[Call], Collection[str]], bool]], ...
] = (
    (FailureKind.HALLUCINATED_CAPABILITY, _hallucinated),
    (FailureKind.WRONG_OP, _wrong_op),
    (FailureKind.MISSING_PARAM, _missing_param),
    (FailureKind.BAD_PARAMS_SHAPE, _bad_shape),
    (FailureKind.SKIPPED_PREVIEW, _skipped_preview),
    (FailureKind.WRONG_PLAN_REF, _wrong_plan),
    (FailureKind.REFUSAL_MISREAD, _misread),
    (FailureKind.BUDGET_EXCEEDED, _over_budget),
)


def _classify(
    task: Task, calls: Sequence[Call], known_ops: Collection[str]
) -> FailureKind | None:
    """The first matching rule, in the order the spec fixes."""
    for kind, matches in _RULES:
        if matches(task, calls, known_ops):
            return kind
    return None


def score_task(
    task: Task, transcript: Transcript, known_ops: Collection[str]
) -> TaskScore:
    """Deterministic over the transcript and the task.

    A run that matched no rule but did not reach the expected outcome (the model
    answered without calling, or called nothing that matches) is ``wrong_op``.
    """
    calls = transcript.calls
    kind = _classify(task, calls, known_ops)
    met = _outcome_met(task, calls, transcript.final)
    repeated = len({_canon(c) for c in calls}) != len(calls)
    refused = any(_is_refused(c) for c in calls)
    first_try = met and kind is None and not refused and not repeated
    if first_try:
        kind = None
    elif kind is None:
        kind = FailureKind.WRONG_OP
    return TaskScore(
        task=task.id,
        area=task.area,
        family=task.family,
        first_try=first_try,
        calls=len(calls),
        failure_kind=kind,
        evidence=_evidence(calls, kind),
    )


def _evidence(calls: Sequence[Call], kind: FailureKind | None) -> int | None:
    """The transcript turn that shows the failure; ``None`` on success."""
    if kind is None:
        return None
    for index, call in enumerate(calls):
        if _is_refused(call):
            return index
    return max(len(calls) - 1, 0) if calls else 0
