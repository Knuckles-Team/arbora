"""The stop of all agents, by one act of a person (ARBORA-OPS-R022.2.36).

``agents.autonomy.stop`` ends the running agents of the caller and refuses new starts until
``agents.autonomy.lift``. An administrator does the same for everybody of the tenant. The
two records stand apart: nobody but an administrator takes the stop of an administrator
back. An agent can call neither.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import build_read_op, build_write_op
from arbora.api.registry import Confirm, OpSpec, PrincipalRule
from arbora.core.agent_names import OWN_WORK_SCOPE

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "handle_agent_stop",
    "operations",
]

#: The right to stop the agents of everybody.
ADMIN_SCOPE = "ops:admin"
#: A stop that is on, or off, stays so; the record decides, so a repeat changes nothing.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    dict.fromkeys(
        ("agents.autonomy.stop", "agents.autonomy.lift"), "arbora.agent_stop:AgentStops"
    )
)


class AgentStopStateParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentStopLiftParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["own", "all"] = Field(
        "own",
        description="own: your agents. all: the agents of everybody (administrators).",
    )


class AgentStopParams(AgentStopLiftParams):
    reason: str = Field("", max_length=500)


class OneStop(BaseModel):
    """One of the two stops. Who set it and why is for that person and administrators."""

    model_config = ConfigDict(extra="forbid")

    stopped: bool
    since_ms: int | None = None
    by: str | None = None
    reason: str | None = None


class AgentStopState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    own: OneStop
    all: OneStop


class AgentStopResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: AgentStopState


def _is_admin(context: Any) -> bool:
    return ADMIN_SCOPE in context.caller.effective_scopes


def _runs_of(context: Any) -> Any:
    """The runs this process works on, with the record of the stop."""
    service = context.services.get("a2a")
    if context.caller.session is None or service is None:
        raise RuntimeError(
            "the stop of all agents needs a verified session and the host"
        )
    return service.authority.runs.stops


def _shown(record: Any, *, whole: bool) -> OneStop:
    if not record.stopped:
        return OneStop(stopped=False)
    told = {"by": record.by, "reason": record.reason or None} if whole else {}
    return OneStop(stopped=True, since_ms=record.at_ms, **told)


async def _state(context: Any, stops: Any) -> dict[str, Any]:
    session = context.caller.session
    own = _shown(await stops.read(session, "own"), whole=True)
    everybody = _shown(await stops.read(session, "all"), whole=_is_admin(context))
    return {"value": AgentStopState(own=own, all=everybody).model_dump(mode="json")}


async def handle_agent_stop(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Stop all agents, allow them again, or say which of the two holds."""
    from arbora.security.session import use_session

    runs = _runs_of(context)
    session = context.caller.session
    scope = params.get("scope", "own")
    if scope == "all" and not _is_admin(context):
        raise OperationRefused("SCOPE_REQUIRED", {"scope": ADMIN_SCOPE})
    with use_session(session):
        if op.id == "agents.autonomy.stop":
            # The record comes first: a start beside it is refused, or ends with the runs.
            await runs.everywhere.write(
                session, scope, stopped=True, reason=params.get("reason", "")
            )
            runs.stop_all(session, everybody=scope == "all")
        elif op.id == "agents.autonomy.lift":
            await runs.everywhere.write(session, scope, stopped=False)
        return await _state(context, runs.everywhere)


def _change(name: str, summary: str, example: str, params: type[BaseModel]) -> OpSpec:
    stops = name == "stop"
    return build_write_op(
        op_id=f"agents.autonomy.{name}",
        summary=summary,
        examples=(example,),
        params=params,
        result=AgentStopResult,
        handler="arbora.api.ops.agent_stop.handle_agent_stop",
        scope=OWN_WORK_SCOPE,
        principals=PrincipalRule.HUMAN_UNDELEGATED,
        confirm=Confirm.NONE if stops else Confirm.PLAN,
        only_a_person=True,
    )


def operations() -> tuple[OpSpec, ...]:
    """The stop, its end, and the state of both."""
    return (
        _change(
            "stop",
            "Stop all your running agents and let no new one start",
            "stop all my agents now",
            AgentStopParams,
        ),
        _change(
            "lift",
            "Let agents start again after a stop of all agents",
            "let my agents work again",
            AgentStopLiftParams,
        ),
        build_read_op(
            op_id="agents.autonomy.state",
            summary="Show whether all agents are stopped, and by whom",
            examples=("are my agents stopped",),
            params=AgentStopStateParams,
            result=AgentStopResult,
            handler="arbora.api.ops.agent_stop.handle_agent_stop",
            scope=OWN_WORK_SCOPE,
        ),
    )


specs = operations
