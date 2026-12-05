"""``evolution.proposals.decide`` is a plan-gated review the engine owns (ARBORA-OPS-R962)."""

# ruff: noqa: F811

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.ops import evolution
from tests.api._loopback_engine import Loopback, loopback  # noqa: F401
from tests.api._served_support import McpAsk, person
from tests.test_served_operation_api import served  # noqa: F401

DIGEST = "d" * 64
PARAMS = {
    "proposal_id": "rev-1",
    "decision": "approve",
    "proposal_digest": DIGEST,
    "reason": "the held-out runs agree",
}


class Reviews:
    """The engine review arm: it owns the stage transition and every refusal."""

    def __init__(self) -> None:
        self.stages = {"rev-1": "evaluated", "rev-2": "draft"}
        self.reviews: list[dict[str, Any]] = []
        self.author = "person:author"

    def review(self, params: dict[str, Any], principal: str) -> Any:
        op = params["op"]
        assert op["op"] == "review"
        self.reviews.append(op)
        rev = op["revision_id"]
        if rev not in self.stages:
            raise EngineRefusal("REVISION_NOT_FOUND")
        if op["digest"] != DIGEST:
            raise EngineRefusal("REVISION_DIGEST_MISMATCH")
        if principal == self.author:
            raise EngineRefusal("REVIEW_SELF_APPROVAL")
        if self.stages[rev] != "evaluated":
            raise EngineRefusal("TRANSITION_REFUSED")
        self.stages[rev] = "published" if op["decision"] == "approve" else "retired"
        return {
            "stage": self.stages[rev],
            "digest": DIGEST,
            "receipt_ref": f"rcpt-{rev}",
        }


def _serve(loop: Loopback, reviews: Reviews, *, released: bool = True) -> None:
    loop.steps.journal_effects = True
    loop.serve_unreleased(
        evolution,
        {"DecisionLog": reviews.review},
        *(("DecisionLogReview",) if released else ()),
    )
    loop.serve({}, "loops:control")


@pytest.mark.spec("ARBORA-OPS-R962")
def test_decide_previews_checks_digest_and_records_the_review(
    loopback: Loopback, monkeypatch: pytest.MonkeyPatch
) -> None:
    reviews = Reviews()
    _serve(loopback, reviews)
    op = {o.id: o for o in evolution.operations()}["evolution.proposals.decide"]
    assert op.confirm is not None
    assert (op.verb.value, op.effect.value, op.confirm.value) == (
        "act",
        "write",
        "plan",
    )
    assert op.scopes == frozenset({"loops:control"})

    # HTTP: the first call previews and sends nothing to the engine.
    preview = loopback.call("evolution.proposals.decide", PARAMS, "d-1")
    assert preview.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert reviews.reviews == []
    done = Loopback.value(
        loopback.confirmed("evolution.proposals.decide", PARAMS, "d-2")
    )
    assert done == {
        "id": "rev-1",
        "state": "published",
        "digest": DIGEST,
        "receipt_ref": "rcpt-rev-1",
    }
    assert [r["decision"] for r in reviews.reviews] == ["approve"]

    # A veto of another evaluated revision retires it.
    reviews.stages["rev-3"] = "evaluated"
    veto = {**PARAMS, "proposal_id": "rev-3", "decision": "veto"}
    retired = Loopback.value(
        loopback.confirmed("evolution.proposals.decide", veto, "d-3")
    )
    assert retired["state"] == "retired"

    # The engine refusals map to closed arbora codes and change nothing.
    expected = {
        "stale": ({**PARAMS, "proposal_digest": "e" * 64}, "PLAN_MISMATCH"),
        "unknown": ({**PARAMS, "proposal_id": "nope"}, "NOT_FOUND"),
        "outside evaluated": ({**PARAMS, "proposal_id": "rev-2"}, "TRANSITION_REFUSED"),
    }
    for name, (params, code) in expected.items():
        refused = loopback.confirmed("evolution.proposals.decide", params, f"r-{name}")
        assert refused.json()["error"]["code"] == code, (name, refused.text)
    assert reviews.stages["rev-2"] == "draft"
    reviews.author = "person:one"
    own = loopback.confirmed(
        "evolution.proposals.decide", {**PARAMS, "proposal_id": "rev-3"}, "r-own"
    )
    assert own.json()["error"]["code"] == "SELF_APPROVAL"

    # MCP: the same preview, then the confirmed execution.
    reviews.author = "person:other"
    reviews.stages["rev-4"] = "evaluated"
    mcp = McpAsk(
        loopback.invocation,
        monkeypatch,
        person("one", extra_scopes=("loops:control",)),
    )
    params = {**PARAMS, "proposal_id": "rev-4"}
    shown = mcp("act", "evolution.proposals.decide", params)
    plan_ref = shown["meta"]["plan"]["plan_ref"]
    ran = mcp(
        "act",
        "evolution.proposals.decide",
        params,
        plan_ref=plan_ref,
        idempotency_key="m-1",
    )
    assert "published" in str(ran) and reviews.stages["rev-4"] == "published"


@pytest.mark.spec("ARBORA-OPS-R962")
def test_decide_refuses_unavailable_without_the_review_arm_and_changes_nothing(
    loopback: Loopback,
) -> None:
    reviews = Reviews()
    _serve(loopback, reviews, released=False)
    refused = loopback.confirmed("evolution.proposals.decide", PARAMS, "u-1")
    assert refused.status_code == 503 and "UNAVAILABLE" in refused.text
    assert reviews.reviews == [] and reviews.stages["rev-1"] == "evaluated"
