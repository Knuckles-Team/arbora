"""What the harness itself keeps about a run (ARBORA-OPS-R867.15).

The host writes these records while the run works, in the name of the person of the run.
They are operations of their own, with a fixed kind of record and a fixed run, so that they
need no question and the engine's general writes still do. Only arbora's own process calls
them; a model that names one is refused.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

import msgpack
from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_write_op
from arbora.api.ops.engine_calls import engine_send
from arbora.api.registry import FreeInRun, OpSpec, PrincipalRule
from arbora.security.run_tool_subset import asking_run_item

__all__ = ["ENVELOPE_OP", "NATIVE_IDEMPOTENCY", "RESULT_OP", "operations", "specs"]

ENVELOPE_OP = "runs.envelope.record"
RESULT_OP = "runs.result.record"
_ENVELOPE_ID = r"^harness-envelope:[0-9a-f]{32}$"
#: The one graph type that an envelope of the harness has, when it names one.
_ENVELOPE_TYPES = frozenset({"", "harness_cycle_outcome"})


class EnvelopeParams(Params):
    node_id: str = Field(pattern=_ENVELOPE_ID)
    properties_msgpack: list[int] = Field(min_length=1, max_length=1_048_576)


class ResultParams(Params):
    work_item_id: str = Field(min_length=1, max_length=512)
    worker_id: str = Field(max_length=512)
    lease_epoch: int = Field(ge=0)
    fencing_token: int = Field(ge=0)
    now_ms: int = Field(ge=0)
    outcome_extension: dict[str, Any]


class RecordResult(Params):
    value: Any = None


def _require_host(context: Any) -> None:
    """The local person of an installation without sign-in passes the principal rule."""
    if context.caller.own_process is not True:
        raise OperationRefused("PRINCIPAL_NOT_ALLOWED", {})


async def handle_envelope_record(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Keep one envelope of the harness cycle; an equal one is there already."""
    _require_host(context)
    try:
        said = msgpack.unpackb(bytes(params["properties_msgpack"]), raw=False)
    except (ValueError, TypeError, msgpack.exceptions.UnpackException):
        said = None
    named = said.get("type", "") if isinstance(said, dict) else None
    if named not in _ENVELOPE_TYPES:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "properties_msgpack"})
    answer = await engine_send(
        context, "CreateNodeIfAbsent", dict(params), idempotent=True
    )
    return {"value": answer}


async def handle_result_record(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Settle the work item of the run that is working here, and of no other."""
    _require_host(context)
    if params["work_item_id"] != asking_run_item():
        raise OperationRefused("INVALID_ARGUMENT", {"field": "work_item_id"})
    body = {
        **params,
        "tenant": str(context.caller.tenant),
        "idempotency_key": str(context.idempotency_key),
        "outcome": "completed",
    }
    answer = await engine_send(context, "CommitWorkItemResult", body, idempotent=True)
    return {"value": answer}


#: The engine replays both by the key of the call.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        ENVELOPE_OP: "medulla:CreateNodeIfAbsent",
        RESULT_OP: "medulla:CommitWorkItemResult",
    }
)


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            op_id=ENVELOPE_OP,
            summary="Keep one envelope of the harness cycle of the present run",
            examples=("arbora keeps what the harness cycle proposed",),
            params=EnvelopeParams,
            result=RecordResult,
            handler="arbora.api.ops.run_records.handle_envelope_record",
            scope="node:write",
            principals=PrincipalRule.HOST_ONLY,
            free_in_run=FreeInRun.ALWAYS,
        ),
        build_write_op(
            op_id=RESULT_OP,
            summary="Settle the work item of the present run with its receipts",
            examples=("arbora records the result of the run",),
            params=ResultParams,
            result=RecordResult,
            handler="arbora.api.ops.run_records.handle_result_record",
            scope="work:write",
            principals=PrincipalRule.HOST_ONLY,
            free_in_run=FreeInRun.ALWAYS,
        ),
    )


specs = operations
