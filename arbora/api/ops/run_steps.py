"""``runs.steps``: what a plan or a process had finished when it ended without a result.

A run that stops at a bound answers with a refusal, not with a part of a result. Its
finished steps are kept beside the journal of processes, in the process identity's own
key space, for the person who started the run (ARBORA-A2A-R038.1). What a connector answered
is not kept, because it can hold a secret that nothing declares (ARBORA-OPS-R918.28).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, NoReturn

from pydantic import Field

from arbora.api.domain.processes.journal import RunKey
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.screening import redact_result, screen_settings
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.plan_fleet_steps import replay_record
from arbora.api.registry import OpSpec
from arbora.core.connector_calls import error_text_logged
from arbora.core.run_end import RUN_NOT_COMPLETED, RunEnd

#: What says how the call of a tool step ended.
_EVIDENCE = (
    "task_id",
    "index",
    "outcome",
    "failure_reason",
    "failed_reference",
    "idempotency_key",
    "audit_ref",
)

_logger = logging.getLogger(__name__)

__all__ = [
    "RunStepsParams",
    "RunStepsResult",
    "handle_runs_steps",
    "operations",
    "refuse_again",
    "require_earlier_result",
    "replayed_run",
    "require_result",
    "specs",
]


class RunStepsParams(Params):
    run_id: str = Field(min_length=1, max_length=512)
    #: The refusal names it beside the ``run_id``: one id can be run more than once.
    attempt: str = Field(min_length=1, max_length=256)


class RunStepsResult(Params):
    run_id: str
    attempt: str
    #: Why the run ended, from one closed list.
    end_reason: str
    #: Each step that began, with its status; a finished agent step has its ``output``.
    tasks: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: Each tool step: how it ended, and the audit reference of its call.
    steps: list[dict[str, Any]] = Field(default_factory=list)


def _key(context: Any, run_id: str) -> RunKey:
    return RunKey(str(context.caller.tenant), str(context.caller.principal), run_id)


async def _journal(context: Any) -> Any:
    from arbora.api.ops.processes import journal_for

    return await journal_for(context)


def _of_an_agent(step: Mapping[str, Any]) -> bool:
    """Whether a finished step has an answer to keep, and not that of a connector."""
    return step.get("status") == "completed" and not step.get("tool_step")


def _kept_tasks(run: Mapping[str, Any], screen: Any) -> dict[str, Any]:
    """The status of each step, and the masked answers of the finished agent steps.

    A run that asked a server with secrets keeps no answer at all.
    """
    tasks: Mapping[str, Mapping[str, Any]] = run.get("tasks") or {}
    kept: dict[str, dict[str, Any]] = {
        name: {"status": step.get("status")} for name, step in tasks.items()
    }
    if error_text_logged():
        for name in filter(lambda name: _of_an_agent(tasks[name]), tasks):
            kept[name]["output"] = redact_result(tasks[name].get("output"), screen)[0]
    return kept


def _without_answers(step: Mapping[str, Any]) -> dict[str, Any]:
    """A tool step without what went to the connector and what came back."""
    kept = {name: step[name] for name in _EVIDENCE if step.get(name) is not None}
    if step.get("items"):
        kept["items"] = [_without_answers(item) for item in step["items"]]
    return kept


async def _keep(context: Any, run: Mapping[str, Any]) -> bool:
    """Keep the steps of a run without a result; whether they can be read again."""
    try:
        screen = screen_settings(context.services["config"])
        journal = await _journal(context)
        await journal.keep_steps(
            _key(context, run["run_id"]),
            attempt=replay_record(context.caller),
            end_reason=run["end_reason"],
            tasks=_kept_tasks(run, screen),
            steps=[_without_answers(step) for step in run.get("steps") or ()],
        )
    except Exception:
        _logger.warning(
            "the steps of run %s are not kept", run["run_id"], exc_info=True
        )
        return False
    return True


def _refusal(
    context: Any, end_reason: str, run_id: str, *, readable: bool
) -> OperationRefused:
    known = {"run_id": run_id, "attempt": replay_record(context.caller)}
    named = known if readable else {}
    return OperationRefused(RUN_NOT_COMPLETED, {"end_reason": end_reason, **named})


async def require_result(context: Any, run: Mapping[str, Any]) -> None:
    """Pass a completed run; for any other keep its finished steps and refuse."""
    if run["end_reason"] == RunEnd.COMPLETED:
        return
    readable = await _keep(context, run)
    raise _refusal(context, run["end_reason"], run["run_id"], readable=readable)


async def refuse_again(context: Any, run_id: str, end_reason: str) -> NoReturn:
    """The refusal of an earlier run of the same request, by its recorded end."""
    attempt = replay_record(context.caller)
    kept = await (await _journal(context)).steps(_key(context, run_id), attempt)
    readable = kept is not None
    end = (kept or {}).get("end_reason", end_reason)
    raise _refusal(context, end, run_id, readable=readable)


async def require_earlier_result(context: Any, run_id: str, end_reason: str) -> None:
    """Pass an earlier run that was completed; refuse any other as it was refused."""
    if end_reason != RunEnd.COMPLETED:
        await refuse_again(context, run_id, end_reason)


async def replayed_run(context: Any, run_id: str, status: str) -> dict[str, Any]:
    """What an earlier run of the same request says; one without a result refuses again."""
    if status == "succeeded":
        return {
            "status": status,
            "end_reason": RunEnd.COMPLETED.value,
            "error": None,
            "output": None,
            "started_order": [],
            "tasks": {},
            "fleet_calls": [],
        }
    end = {"cancelled": RunEnd.RUN_CANCELLED}.get(status, RunEnd.RUN_FAILED)
    await refuse_again(context, run_id, end.value)


async def handle_runs_steps(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The finished steps of the caller's own run; for anyone else there is no such run."""
    run_id, attempt = params["run_id"], params["attempt"]
    kept = await (await _journal(context)).steps(_key(context, run_id), attempt)
    if kept is None:
        raise OperationRefused("RUN_NOT_FOUND", {})
    return {
        "run_id": run_id,
        "attempt": attempt,
        **{name: kept[name] for name in ("end_reason", "tasks", "steps")},
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="runs.steps",
            summary="Read the finished steps of an own run that ended without a result",
            examples=("what had this stopped plan finished",),
            params=RunStepsParams,
            result=RunStepsResult,
            handler="arbora.api.ops.run_steps.handle_runs_steps",
            scope="kg:read",
        ),
    )


specs = operations
