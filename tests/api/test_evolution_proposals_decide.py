"""``evolution.proposals.decide`` records one engine review (ARBORA-OPS-R962)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import evolution
from arbora.observer import emit as emit_module
from arbora.observer.emit import EventQueue
from arbora.pin_lag import medulla as pin_lag
from tests.api._lane_double import EngineDouble, context

OP = next(o for o in evolution.operations() if o.id == "evolution.proposals.decide")
PARAMS = {
    "proposal_id": "rev-1",
    "decision": "approve",
    "proposal_digest": "sha256:" + "a" * 64,
    "reason": "evaluated and reviewed",
}


def _review_arm_served(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(evolution, "require_models", lambda names: None)


@pytest.mark.spec("ARBORA-OPS-R962")
@pytest.mark.asyncio
async def test_decide_previews_checks_digest_and_records_the_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla import EngineResponseError

    queue = EventQueue()
    monkeypatch.setattr(emit_module, "QUEUE", queue)
    # The operation is a planned write behind the loops control scope.
    assert OP.confirm is not None and OP.confirm.name == "PLAN"
    assert OP.scopes == {"loops:control"} and OP.effect.name == "WRITE"

    _review_arm_served(monkeypatch)
    for decision, stage in (("approve", "published"), ("veto", "retired")):
        client = EngineDouble(
            DecisionLog={"revision_id": "rev-1", "stage": stage, "receipt_ref": "r-1"}
        )
        answer = await evolution.handle_proposals_decide(
            context(client, monkeypatch), {**PARAMS, "decision": decision}, OP
        )
        assert answer == {
            "id": "rev-1",
            "state": stage,
            "digest": PARAMS["proposal_digest"],
            "receipt_ref": "r-1",
        }
        _, sent, _, key = client.sent[0]
        assert sent["op"] == {
            "op": "review",
            "revision_id": "rev-1",
            "decision": decision,
            "digest": PARAMS["proposal_digest"],
            "reason": PARAMS["reason"],
        }
        assert key == "key-1"  # a repeat returns the stored receipt
    events = []
    while queue.qsize():
        events.append(queue.get_nowait())
    assert [(e.kind, e.subject, e.state, dict(e.attrs)) for e in events] == [
        ("evolution_proposal", "rev-1", "published", {"decision": "approve"}),
        ("evolution_proposal", "rev-1", "retired", {"decision": "veto"}),
    ]

    for engine_code, expected in (
        ("REVISION_NOT_FOUND", "NOT_FOUND"),
        ("REVISION_DIGEST_MISMATCH", "PLAN_MISMATCH"),
        ("TRANSITION_REFUSED", "TRANSITION_REFUSED"),
        ("REVIEW_SELF_APPROVAL", "SELF_APPROVAL"),
    ):
        client = EngineDouble(DecisionLog=EngineResponseError(engine_code, "no"))
        with pytest.raises(OperationRefused) as refused:
            await evolution.handle_proposals_decide(
                context(client, monkeypatch), PARAMS, OP
            )
        assert refused.value.code == expected
    assert queue.qsize() == 0  # a refused review emits nothing


@pytest.mark.spec("ARBORA-OPS-R962")
@pytest.mark.asyncio
async def test_decide_is_unavailable_when_the_engine_has_no_review_arm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(names: Any) -> None:
        raise pin_lag.PinLagUnavailable("DecisionLogOpReview")

    monkeypatch.setattr(evolution, "require_models", missing)
    client = EngineDouble(DecisionLog={})
    with pytest.raises(OperationRefused) as refused:
        await evolution.handle_proposals_decide(
            context(client, monkeypatch), PARAMS, OP
        )
    assert refused.value.code == "UNAVAILABLE"
    assert client.sent == []  # no state change
