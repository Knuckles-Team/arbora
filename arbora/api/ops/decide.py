"""The two acts of a recommendation: another person approves it, who made it commits it.

A policy can demand an approval of each decision under it (ARBORA-OPS-R021.1, R863). Then
one person approves the sealed record with ``decide.recommendation.approve``, and the
caller who asked for the decision commits it with ``decide.commit`` and the reference of
that approval. Both run with the caller's own rights. The engine writes who approved, takes
a commit only from who made the decision, and counts an approval for one record, one digest
and never for the approver's own decision. Its refusals pass through unchanged.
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
    Idempotency,
    OpSpec,
    PrincipalRule,
    Verb,
)


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DecideCommitRequest(_Params):
    record: dict[str, Any] = Field(
        min_length=1,
        description="The sealed record as ``eg.query.Decide`` answered it.",
    )
    approval: str | None = Field(
        default=None,
        max_length=256,
        description="The ``approval_ref`` that ``decide.recommendation.approve`` answered.",
    )


class DecideCommitParams(_Params):
    request: DecideCommitRequest


class DecideCommitResult(_Params):
    value: dict[str, Any]


async def handle_decide_commit(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Write the caller's own decision to the decision log, with its approval."""
    request = params["request"]
    asked = {"op": "commit", "record": request["record"]}
    if request.get("approval") is not None:
        asked["approval"] = request["approval"]
    with caller_body():
        answer = await engine_send(context, "DecisionLog", {"op": asked})
    committed = record_of(answer)
    if committed.get("record_id") != request["record"].get("record_id"):
        raise OperationRefused("UNAVAILABLE", {"reason": "engine result mismatch"})
    return {"value": committed}


class RecommendationApproveParams(_Params):
    record_id: str = Field(min_length=1, max_length=256)
    record_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class RecommendationApproveResult(_Params):
    value: dict[str, Any]


APPROVE_SCOPE = "approvals:decide"
#: The right that the engine asks of whoever writes to the decision log.
COMMIT_SCOPE = "agent:decision-write"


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
            summary="Carry out your own decision, with the approval of another person",
            examples=("carry out this approved recommendation",),
            params=DecideCommitParams,
            result=DecideCommitResult,
            binding=Composite(handler="arbora.api.ops.decide.handle_decide_commit"),
            scopes=frozenset({COMMIT_SCOPE}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
    )


specs = operations

#: The approval and the decision are rows of the engine's decision log (R021.1, R863).
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "decide.commit": "medulla:DecisionLog",
        "decide.recommendation.approve": "medulla:DecisionLog",
    }
)

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "RecommendationApproveParams",
    "handle_recommendation_approve",
    "DecideCommitParams",
    "DecideCommitRequest",
    "DecideCommitResult",
    "handle_decide_commit",
    "operations",
    "specs",
]
