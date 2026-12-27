"""Recurring DCA plans: ``dca.plans.set`` and ``dca.plans.pause`` (ARBORA-DATA-MARKET-R006).

No plan starts or resumes in this release (ARBORA-DATA-MARKET-R006.1). Its owner or an
administrator can still pause one.

A plan is one engine graph node ``dca-plan:<tenant>:<plan_id>`` that carries its
``revision``. Arbora holds no plan state: a write swaps the node only from the revision
the caller read, so two writers cannot both win (``CONFLICT``).
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

import msgpack
from pydantic import Field

from arbora.api.domain.finance.dca import DCA_CLOSED
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_write_op
from arbora.api.ops.engine_calls import decode, engine_send
from arbora.api.registry import OpSpec
from arbora.api.registry.offer import not_offered
from arbora.run_origin import controls_every_run

SCOPE = "finance:track"
#: The engine replays a plan write by the node swap it holds.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "dca.plans.set": "medulla:CompareAndSetNodeFields",
        "dca.plans.pause": "medulla:CompareAndSetNodeFields",
    }
)
_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"


class DcaPlanSetParams(Params):
    plan_id: str = Field(pattern=_ID)
    symbol: str = Field(min_length=1, max_length=32)
    account: str = Field(min_length=1, max_length=256)
    amount: str = Field(pattern=r"^\d+(\.\d+)?$", max_length=64)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    timezone: str = Field(min_length=1, max_length=64)
    recurrence: str = Field(min_length=1, max_length=256)
    bounds: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["paper", "live"] = "paper"
    expected_revision: int = Field(default=0, ge=0)


class DcaPlanPauseParams(Params):
    plan_id: str = Field(pattern=_ID)
    paused: bool = True
    expected_revision: int = Field(ge=1)


class DcaPlanResult(Params):
    value: dict[str, Any]


def plan_node_id(tenant: str, plan_id: str) -> str:
    return f"dca-plan:{tenant}:{plan_id}"


def _pack(value: Mapping[str, Any]) -> bytes:
    return msgpack.packb(dict(value), use_bin_type=True)


def _props(blob: Any) -> dict[str, Any]:
    if isinstance(blob, (bytes, bytearray, memoryview)):
        blob = msgpack.unpackb(bytes(blob), raw=False)
    return dict(blob) if isinstance(blob, Mapping) else {}


async def _read(context: Any, node: str, tenant: str) -> dict[str, Any] | None:
    rows = decode(
        await engine_send(context, "GetNodePropertiesBatch", {"node_ids": [node]})
    )
    for row in rows or ():
        if (
            isinstance(row, (list, tuple))
            and len(row) == 2
            and row[0] == node
            and row[1]
        ):
            found = _props(row[1])
            # A plan of another tenant answers exactly like an absent one.
            return found if found.get("tenant_id") == tenant else None
    return None


def _took(answer: Any) -> bool:
    if isinstance(answer, Mapping):
        answer = answer.get("swapped", answer.get("updated", True))
    return answer is not False


def _closed() -> OperationRefused:
    return OperationRefused("UNAVAILABLE", {"reason": DCA_CLOSED})


async def _own_plan(context: Any, node: str) -> dict[str, Any]:
    """The plan, for its owner or an administrator; for anybody else it is not there."""
    caller = context.caller
    found = await _read(context, node, str(caller.tenant)) or {}
    his_own = found.get("owner") == caller.principal
    if not found or not (his_own or controls_every_run(caller.session)):
        raise OperationRefused("NOT_FOUND")
    return found


@not_offered("ARBORA-DATA-MARKET-R006")
async def handle_dca_plans_set(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    raise _closed()


async def handle_dca_plans_pause(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    if not params["paused"]:
        raise _closed()
    node = plan_node_id(str(context.caller.tenant), params["plan_id"])
    current = await _own_plan(context, node)
    revision = int(current["revision"])
    if revision != params["expected_revision"]:
        raise OperationRefused("CONFLICT", {"revision": revision})
    won = await engine_send(
        context,
        "CompareAndSetNodeFields",
        {
            "node_id": node,
            "conditions_msgpack": _pack({"revision": revision}),
            "updates_msgpack": _pack(
                {"revision": revision + 1, "paused": params["paused"]}
            ),
        },
    )
    if not _took(won):
        raise OperationRefused("CONFLICT", {"revision": revision})
    return {
        "value": {
            "plan_id": params["plan_id"],
            "revision": revision + 1,
            "paused": params["paused"],
        }
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            op_id="dca.plans.set",
            summary="Create or revise a recurring DCA plan",
            examples=("set up a monthly dollar-cost-averaging plan",),
            params=DcaPlanSetParams,
            result=DcaPlanResult,
            handler="arbora.api.ops.dca.handle_dca_plans_set",
            scope=SCOPE,
        ),
        build_write_op(
            op_id="dca.plans.pause",
            summary="Pause or resume a recurring DCA plan",
            examples=("pause my DCA plan",),
            params=DcaPlanPauseParams,
            result=DcaPlanResult,
            handler="arbora.api.ops.dca.handle_dca_plans_pause",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "handle_dca_plans_pause",
    "handle_dca_plans_set",
    "operations",
    "plan_node_id",
    "specs",
]
