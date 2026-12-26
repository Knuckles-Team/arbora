"""The connector tool a plan step calls: idempotency keys, replay and the governed caller (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.answer_json import answer_default

#: Step failures that are refusals rather than failed calls (the harness outcome).
_REFUSED_STEP_CODES = frozenset(
    {"SCOPE_DENIED", "CONFIRMATION_REQUIRED", "STEP_UP_REQUIRED", "UNAVAILABLE"}
)


#: What a finished step holds in place of a result that cannot be written.
RESULT_NOT_WRITTEN = MappingProxyType(
    {
        "carried_out": True,
        "note": "The call was carried out. Its result is not kept.",
    }
)


def _kept_result(result: Any) -> Any:
    """The result of a finished call as data (ARBORA-RELEASE-R003.4.11).

    The call has had its effect. A result that cannot be written never makes the step look
    failed, because whoever repeats a failed step calls the connector a second time.
    """
    try:
        return json.loads(json.dumps(result, default=answer_default))
    except (RecursionError, TypeError, ValueError) as unwritten:
        return {**RESULT_NOT_WRITTEN, "reason": type(unwritten).__name__}


def step_idempotency_key(record_id: str, task_id: str, index: int) -> str:
    """The key of one step call: the run's replay record, task and index.

    ``record_id`` is the run's replay record (:func:`replay_record`). A replay
    of the same served call makes the same calls with the same keys, so the
    effect journal returns the recorded outcome and runs no second effect.
    """
    return f"plan-step:{record_id}:{task_id}:{index}"


def replay_record(caller: Any) -> str:
    """The replay record of a run: the pipeline-bound request identity.

    The invoke pipeline binds a governed call's ``request_id`` to the tenant,
    the principal, the operation and the caller's idempotency key, so a replay
    of the same served call carries the same value. The engine decision record
    id is not stable: each ``Decide`` stamps its own ``created_at_ms``.
    """
    request_id = getattr(caller, "request_id", None)
    if not isinstance(request_id, str) or not request_id:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "the run has no bound replay identity"}
        )
    return f"run-{request_id[:32]}"


def _audit_fields(outcome: Any) -> dict[str, Any]:
    details = getattr(outcome, "details", None)
    ref = details.get("audit_ref") if isinstance(details, Mapping) else None
    return {"audit_ref": ref} if ref else {}


@dataclass
class FleetStepTools:
    """The connector tools that the steps of one plan call (ARBORA-RELEASE-R003.4.5).

    Each call goes through the invoke pipeline as ``fleet.call``: the same
    effect authority, audit reservation and effect journal as any other
    governed write. A tool the plan does not name, a tool that needs a plan
    confirmation or a console step-up, and a tool whose scopes the caller lacks
    are refused as data for the step, never run.
    """

    context: Any
    allowed: frozenset[tuple[str, str]]
    record_id: str = ""
    ledger: list[dict[str, Any]] = field(default_factory=list)
    _counts: dict[str, int] = field(default_factory=dict)

    async def call(
        self,
        task_id: str,
        server: str,
        tool: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        index = self._next_index(task_id)
        key = step_idempotency_key(self.record_id, task_id, index)
        entry: dict[str, Any] = {
            "sequence": len(self.ledger) + 1,
            "task_id": task_id,
            "index": index,
            "idempotency_key": key,
            "server": server,
            "tool": tool,
            "arguments": arguments,
        }
        self.ledger.append(entry)
        try:
            return await self._invoke(entry, key)
        except OperationRefused as exc:
            entry.update(ok=False, error=exc.code, details=exc.details)
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "the step sees the failure as data", exc_info=True
            )
            entry.update(ok=False, error=type(exc).__name__)
        return {"ok": False, "error": entry["error"]}

    def _next_index(self, task_id: str) -> int:
        self._counts[task_id] = self._counts.get(task_id, 0) + 1
        return self._counts[task_id]

    async def _require_allowed(self, entry: dict[str, Any]) -> None:
        """Refuse a call before any effect when nobody may make it in a run."""
        from arbora.api.ops.research import FleetCaller
        from arbora.api.registry import Confirm

        server, tool, arguments = entry["server"], entry["tool"], entry["arguments"]
        if (server, tool) not in self.allowed:
            raise OperationRefused(
                "SCOPE_DENIED", {"reason": "the plan does not name this tool"}
            )
        if self.context.services.get("plan_step_invoke") is None:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the invoke pipeline is not bound"}
            )
        decision = await FleetCaller(self.context).decision(server, tool, arguments)
        if decision.confirm != Confirm.NONE:
            raise OperationRefused(
                "CONFIRMATION_REQUIRED",
                {"reason": "the tool needs a human-confirmed plan"},
            )

    async def _invoke(self, entry: dict[str, Any], key: str) -> dict[str, Any]:
        from arbora.security.operation_result import OpError

        await self._require_allowed(entry)
        outcome = await self.context.services["plan_step_invoke"](
            "fleet.call",
            {
                "server": entry["server"],
                "tool": entry["tool"],
                "arguments": entry["arguments"],
            },
            _step_caller(self.context.caller),
            key,
        )
        if isinstance(outcome, OpError) or outcome.code != "OK":
            entry.update(ok=False, error=outcome.code, details=dict(outcome.details))
            return {"ok": False, "error": outcome.code}
        value = outcome.value
        result = value.get("value") if isinstance(value, Mapping) else value
        entry["result"] = _kept_result(result)
        entry["ok"] = True
        entry.update(_audit_fields(outcome))
        return {"ok": True, "result": entry["result"]}

    async def run_step(
        self, task_id: str, server: str, tool: str, arguments: Mapping[str, Any]
    ) -> Any:
        """One typed tool step as the harness caller sees it (R003.4.9)."""
        from meristem.graph import ToolStepResult

        done = await self.call(task_id, server, tool, dict(arguments))
        if done["ok"]:
            return ToolStepResult(result=done["result"])
        code = str(done["error"])
        outcome: Literal["refused", "failed"] = (
            "refused" if code in _REFUSED_STEP_CODES else "failed"
        )
        return ToolStepResult(outcome=outcome, error=code)


def _plan_calls(plan: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [t for t in plan["tasks"] if isinstance(t.get("call"), Mapping)]


def _step_caller(caller: Any) -> Any:
    """The caller a plan step calls with: a run holds no approval scope."""
    from arbora.api.mcp.caller import caller_from_session
    from arbora.security.run_rights import without_approvals

    session = getattr(caller, "session", None)
    narrowed = without_approvals(session)
    if narrowed is session:
        return caller
    return caller_from_session(
        narrowed,
        credential_kind=caller.credential_kind,
        request_id=caller.request_id,
        mfa_at_ms=caller.mfa_at_ms,
    )


def fleet_step_tools(context: Any, plan: Mapping[str, Any]) -> FleetStepTools | None:
    """The governed tools of one run: exactly the calls that its plan declares.

    Each call goes through the invoke pipeline under the caller's authority.
    """
    calls = _plan_calls(plan)
    if not calls:
        return None
    return FleetStepTools(
        context,
        frozenset((t["call"]["server"], t["call"]["tool"]) for t in calls),
        replay_record(context.caller),
    )


def _fleet_calls(fleet: FleetStepTools | None) -> list[dict[str, Any]]:
    """The recorded fleet calls of one plan run, in call order."""
    return list(fleet.ledger) if fleet is not None else []


#: The governed caller of the run in flight. The harness holds one process-wide
#: tool-caller slot; each run reads its own caller from this context variable.
_RUN_TOOLS: ContextVar[FleetStepTools | None] = ContextVar(
    "plan_step_tools", default=None
)


async def governed_tool_caller(
    server: str, tool: str, arguments: Mapping[str, Any], task_id: str
) -> Any:
    """The harness ``ToolCaller``: route a typed step to the run's governed tools."""
    from meristem.graph import ToolStepResult

    fleet = _RUN_TOOLS.get()
    if fleet is None:
        return ToolStepResult(outcome="refused", error="UNAVAILABLE")
    return await fleet.run_step(task_id, server, tool, arguments)
