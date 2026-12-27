"""Decide operations are service-only (ARBORA-OPS-R021.1)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.api.invoke.personal_acts import is_personal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import principal_rule
from arbora.api.ops import decide
from arbora.api.registry import PrincipalRule
from arbora.core.claims import params_digest
from tests.api._ops_support import service_context
from tests.api._support import make_verified_caller

_caller = make_verified_caller("decide:commit")


def _op():
    (op,) = [o for o in decide.operations() if o.id == "decide.commit"]
    return op


def test_decide_commit_is_service_only() -> None:
    op = _op()
    assert op.id == "decide.commit"
    human = _caller(principal_kind="human")
    assert principal_rule(op, human) is not None, "a human-scoped token must be refused"


def test_decide_commit_allows_a_service_principal() -> None:
    op = _op()
    service = _caller(principal_kind="service")
    assert principal_rule(op, service) is None


@pytest.mark.spec("ARBORA-OPS-R021.1")
def test_commit_calls_engine_client_not_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    op = _op()
    assert principal_rule(op, _caller(principal_kind="human")) is not None
    assert principal_rule(op, _caller(principal_kind="service")) is None
    sent: list[tuple[str, dict]] = []

    async def fake_send(context, method, params, *, idempotent=False):
        sent.append((method, params))
        assert idempotent is True
        return {"record_id": "rec-1", "replayed": False}

    monkeypatch.setattr(decide, "engine_send", fake_send)
    context = service_context(
        tenant="tenant:one",
        decide_runner=object(),  # a composed runner is never read
    )
    context.caller.principal = "service:decider"
    request = {"record": {"kind": "route"}}
    result = asyncio.run(decide.handle_decide_commit(context, {"request": request}, op))
    assert sent == [("DecisionCommit", {"request": request})]
    assert result["value"]["record_id"] == "rec-1"
    assert result["value"]["record_digest"] == params_digest({"kind": "route"})
    assert result["provenance"] == {
        "op": "decide.commit",
        "tenant": "tenant:one",
        "principal": "service:decider",
    }


@pytest.mark.spec("ARBORA-OPS-R021.1")
def test_absent_engine_client_refuses_unavailable() -> None:
    context = service_context(tenant="tenant:one")
    context.client = None
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(decide.handle_decide_commit(context, {"request": {}}, _op()))
    assert refused.value.code == "UNAVAILABLE"


# --- recommendation approval (ARBORA-OPS-R863) ---------------------------------------------


APPROVED = {"record_id": "r1", "record_digest": "a" * 64}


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
