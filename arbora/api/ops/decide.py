"""Decide operations: service-executed commit (ARBORA-OPS-R021.1).

The commit path runs only under the service executor so no caller can
materialize an agent decision using only a human-scoped token. The handler
sends the engine ``DecisionCommit`` method through the composition root's
client; there is no runner seam. When the pinned policy requires approval the
request names the approval that a person gave with ``decide.recommendation.approve``.
The engine checks it, so its ``APPROVAL_MISSING`` and ``APPROVAL_STALE`` pass through
unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._decide import record_of
from arbora.api.ops.engine_calls import caller_body, engine_send
from arbora.api.registry import (
    AuditClass,
    Composite,
    Effect,
    Executor,
    Idempotency,
    OpSpec,
    PrincipalRule,
    SubjectRef,
    SubjectSource,
    Verb,
)
from arbora.core.claims import params_digest


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DecideCommitParams(_Params):
    request: dict[str, Any] = Field(min_length=0)


class DecideCommitResult(_Params):
    value: dict[str, Any]
    provenance: dict[str, str]


async def handle_decide_commit(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Commit one decision record through the engine as the service executor."""
    if getattr(context, "client", None) is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "engine client is not bound"})
    request = dict(params["request"])
    with caller_body():
        answer = await engine_send(
            context, "DecisionCommit", {"request": request}, idempotent=True
        )
    value = dict(answer) if isinstance(answer, Mapping) else {"result": answer}
    value["record_digest"] = params_digest(request.get("record", request))
    return {
        "value": value,
        "provenance": {
            "op": op.id,
            "tenant": str(context.caller.tenant),
            "principal": str(getattr(context.caller, "principal", "")),
        },
    }


class RecommendationApproveParams(_Params):
    record_id: str = Field(min_length=1, max_length=256)
    record_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class RecommendationApproveResult(_Params):
    value: dict[str, Any]


APPROVE_SCOPE = "approvals:decide"


async def handle_recommendation_approve(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Store the caller's approval of one decision record in the engine.

    The engine writes who approved and when, from the verified caller and its own clock.
    The commit names the approval that this answers; the engine counts it for this record
    and this digest only. The scope is checked first and a refusal makes no engine call.
    """
    if APPROVE_SCOPE not in (getattr(context.caller, "effective_scopes", None) or ()):
        raise OperationRefused("SCOPE_REQUIRED", {"missing_scopes": [APPROVE_SCOPE]})
    subject = {"approves": "record", **params}
    asked = {"op": "approve", "subject": subject, "tenant_id": context.caller.tenant}
    approval = record_of(await engine_send(context, "DecisionLog", {"op": asked}))
    if approval.get("subject") != subject or not approval.get("approval_ref"):
        raise OperationRefused("UNAVAILABLE", {"reason": "engine result mismatch"})
    return {"value": {"approval": approval}}


def operations() -> tuple[OpSpec, ...]:
    return (
        OpSpec(
            id="decide.recommendation.approve",
            verb=Verb.ACT,
            summary="Approve one recommendation by its record digest",
            examples=("approve this recommendation",),
            params=RecommendationApproveParams,
            result=RecommendationApproveResult,
            binding=Composite(
                handler="arbora.api.ops.decide.handle_recommendation_approve"
            ),
            scopes=frozenset({APPROVE_SCOPE}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.IDENTITY_CHAIN,
            principals=PrincipalRule.HUMAN,
        ),
        *_commit_operations(),
    )


def _commit_operations() -> tuple[OpSpec, ...]:
    return (
        OpSpec(
            id="decide.commit",
            verb=Verb.ACT,
            summary="Commit an agent decision through the service executor",
            examples=("commit this routing decision",),
            params=DecideCommitParams,
            result=DecideCommitResult,
            binding=Composite(handler="arbora.api.ops.decide.handle_decide_commit"),
            scopes=frozenset({"decide:commit"}),
            executor_scopes=frozenset({"decide:commit"}),
            effect=Effect.WRITE,
            executor=Executor.SERVICE,
            principals=PrincipalRule.SERVICE_ONLY,
            subject=SubjectRef(source=SubjectSource.CALLER_TENANT),
            audit=AuditClass.EVENT,
        ),
    )


specs = operations

#: The approval is one row of the engine's decision log (R863).
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "decide.recommendation.approve": "medulla:DecisionLog",
    }
)

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "RecommendationApproveParams",
    "handle_recommendation_approve",
    "DecideCommitParams",
    "DecideCommitResult",
    "handle_decide_commit",
    "operations",
    "specs",
]
