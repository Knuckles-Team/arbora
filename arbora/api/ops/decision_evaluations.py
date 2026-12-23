"""Decision evaluation reads (ARBORA-OPS-R939).

``decisions.evaluations.read`` forwards the engine's ``DecisionEval`` ``receipts``
and ``timeline`` actions. The method also submits evaluations, so the view is a
closed parameter: no other action of the method can be named here. Arbora holds
no receipt; the tenant is the verified caller's.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field

from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import OpSpec

SCOPE = "admin:decision-eval"
#: The rows of each view, under the engine's own field name.
_ROWS: Mapping[str, str] = MappingProxyType(
    {"receipts": "receipts", "timeline": "entries"}
)


class DecisionEvaluationsParams(Params):
    view: Literal["receipts", "timeline"] = Field(
        description="`receipts` in digest order, or `timeline` in submission order"
    )
    after: str | None = Field(default=None, min_length=1, max_length=128)
    limit: int = Field(default=50, ge=1, le=50)


class DecisionEvaluationsResult(Params):
    receipts: list[dict[str, Any]] | None = None
    entries: list[dict[str, Any]] | None = None
    next_after: str | None = None


async def handle_decision_evaluations_read(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One page of evaluation receipts, as the engine pages it."""
    view = params["view"]
    rows_field = _ROWS[view]
    request: dict[str, Any] = {
        "tenant_id": str(context.caller.tenant),
        "limit": params.get("limit", 50),
    }
    if params.get("after") is not None:
        request["after"] = params["after"]
    page = await engine_send(
        context, "DecisionEval", {"op": {"op": view, "request": request}}
    )
    rows = page.get(rows_field) if isinstance(page, Mapping) else None
    if not isinstance(rows, list):
        raise unavailable("engine result malformed")
    return {rows_field: rows, "next_after": page.get("next_after")}


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="decisions.evaluations.read",
            summary="Page the evaluation receipts of decision policies, or their timeline",
            examples=("show the evaluation receipts of our decision policies",),
            params=DecisionEvaluationsParams,
            result=DecisionEvaluationsResult,
            handler=f"{__name__}.handle_decision_evaluations_read",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "SCOPE",
    "DecisionEvaluationsParams",
    "DecisionEvaluationsResult",
    "handle_decision_evaluations_read",
    "operations",
    "specs",
]
