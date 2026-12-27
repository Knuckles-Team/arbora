"""Who commits and who approves a decision (ARBORA-OPS-R021.1, R863)."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from pydantic import ValidationError

from arbora.api.invoke.personal_acts import is_personal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import principal_rule
from arbora.api.ops import decide
from arbora.api.registry import PrincipalRule
from tests.api._support import make_verified_caller

_caller = make_verified_caller("decide:commit")


def _op():
    (op,) = [o for o in decide.operations() if o.id == "decide.commit"]
    return op


async def _commit(
    monkeypatch: pytest.MonkeyPatch, answer: Mapping[str, object], **request: object
) -> tuple[object, list]:
    from tests.api._engine_double import EngineDouble
    from tests.api._engine_double import context as engine_context

    engine = EngineDouble(monkeypatch)
    engine.serve("DecisionLog", lambda _params: answer)
    engine.install()
    context = engine_context(scopes=frozenset({"agent:decision-write"}))
    try:
        said = await decide.handle_decide_commit(context, {"request": request}, _op())
        return said, engine.sent
    except OperationRefused as refused:
        return refused.code, engine.sent


@pytest.mark.spec("ARBORA-OPS-R021.1")
@pytest.mark.parametrize("kind", ["human", "service"])
def test_who_made_the_decision_may_commit_it_a_person_too(kind: str) -> None:
    op = _op()
    assert principal_rule(op, _caller(principal_kind=kind)) is None
    assert op.scopes == {"agent:decision-write"}


@pytest.mark.spec("ARBORA-OPS-R021.1")
async def test_a_commit_carries_the_record_and_the_approval_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, held = {"record_id": "rec-1"}, {"record_id": "rec-1", "replayed": False}
    said, sent = await _commit(monkeypatch, held, record=record, approval="approval:1")
    assert said == {"value": held}
    ((method, params, *_),) = sent
    assert method == "DecisionLog"
    assert params["op"] == {
        "op": "commit",
        "record": record,
        "approval": "approval:1",
    }
    # No approval is no field: the policy of the decision says whether one is needed.
    _, sent = await _commit(monkeypatch, held, record=record, approval=None)
    assert sent[0][1]["op"] == {"op": "commit", "record": record}
    other = {"record_id": "rec-2"}
    assert (await _commit(monkeypatch, other, record=record))[0] == "UNAVAILABLE"


# --- recommendation approval (ARBORA-OPS-R863) ---------------------------------------------


APPROVED = {"record_id": "r1", "record_digest": "sha256:" + "a" * 64}


def _approval(**changed: object) -> dict[str, object]:
    """What the engine answers: it wrote who approved and when."""
    return {
        "approval_ref": "approval:" + "b" * 64,
        "approved_at_ms": 99,
        "reviewer_principal": "principal:one",
        "subject": {"approves": "record", **APPROVED},
        **changed,
    }


async def _approve(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, object], *scopes: str
) -> tuple[object, list]:
    from tests.api._engine_double import EngineDouble
    from tests.api._engine_double import context as engine_context

    ops = {op.id: op for op in decide.operations()}
    engine = EngineDouble(monkeypatch)
    engine.serve("DecisionLog", lambda _params: answer)
    engine.install()
    context = engine_context(scopes=frozenset(scopes))
    try:
        return await decide.handle_recommendation_approve(
            context, APPROVED, ops["decide.recommendation.approve"]
        ), engine.sent
    except OperationRefused as refused:
        return refused.code, engine.sent


@pytest.mark.spec("ARBORA-OPS-R863")
async def test_a_person_approves_one_record_and_the_engine_writes_who(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said, sent = await _approve(monkeypatch, _approval(), "approvals:decide")
    assert said == {"value": {"approval": _approval()}}
    ((method, params, *_),) = sent
    assert method == "DecisionLog"
    asked = params["op"]
    # The request names nobody: the approver is the verified caller.
    assert set(asked) == {"op", "subject", "tenant_id"}
    assert (asked["op"], asked["subject"]) == ("approve", _approval()["subject"])


@pytest.mark.spec("ARBORA-OPS-R863")
async def test_an_approval_needs_the_right_and_counts_for_the_named_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await _approve(monkeypatch, _approval()) == ("SCOPE_REQUIRED", [])
    other = _approval(subject={"approves": "record", **APPROVED, "record_id": "r2"})
    said, _ = await _approve(monkeypatch, other, "approvals:decide")
    assert said == "UNAVAILABLE"


def test_only_a_person_may_call_it_and_never_a_run() -> None:
    ops = {op.id: op for op in decide.operations()}
    assert ops["decide.recommendation.approve"].principals is PrincipalRule.HUMAN
    assert is_personal("decide.recommendation.approve", APPROVED)
    # The engine's own method does the same act, so it is as personal.
    direct = {"op": {"op": "approve", "subject": {"approves": "record", **APPROVED}}}
    assert is_personal("eg.coordination.DecisionLog", direct)


@pytest.mark.spec("ARBORA-OPS-R863")
def test_the_approval_names_a_digest_as_the_engine_writes_it() -> None:
    held = decide.RecommendationApproveParams.model_validate(APPROVED)
    assert held.record_digest == APPROVED["record_digest"]
    with pytest.raises(ValidationError):
        decide.RecommendationApproveParams.model_validate(
            {**APPROVED, "record_digest": "a" * 64}
        )
