"""What a session asks arbora as its person, outside of every run (ARBORA-ACP-R001.11.11)."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import acp
import pytest

from arbora.acp import central_runtime
from arbora.security.operation_result import OpError, OpResult

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.11")

PREVIEW = OpError("CONFIRMATION_REQUIRED", {"plan_ref": "plan-1"})


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Calls as the person; ``answers`` come one after the other."""
    sent: list[dict[str, Any]] = []

    async def run(op: str, *answers: Any) -> dict[str, Any]:
        left = list(answers)

        async def invoke(_op: str, params: Any, *_: Any, **named: Any) -> Any:
            sent.append({**params, "plan_ref": named.get("plan_ref")})
            return left.pop(0)

        monkeypatch.setattr(central_runtime, "invoke", invoke)
        monkeypatch.setattr(central_runtime, "use_session", nullcontext)
        host: Any = SimpleNamespace(invocation=SimpleNamespace(services=None))
        caller = SimpleNamespace(session=None)
        ask = central_runtime.CentralACPFactory.asked_by_person
        return await ask(host, caller, op, {"approval_id": "a"})

    return SimpleNamespace(run=run, sent=sent)


async def test_the_choice_of_the_person_confirms_one_preview(asked):
    done = OpResult({"decided": True})
    assert await asked.run("approvals.decide", PREVIEW, done) == {"decided": True}
    assert [one["plan_ref"] for one in asked.sent] == [None, "plan-1"]


@pytest.mark.parametrize("op", ["fleet.call", "finance.orders.place", "agents.run"])
async def test_nothing_else_is_done_in_the_name_of_the_person(asked, op):
    with pytest.raises(PermissionError):
        await asked.run(op, PREVIEW, OpResult({}))
    assert asked.sent == []


@pytest.mark.parametrize(
    "second",
    [
        # What was shown changed after the yes, so the yes counts for nothing.
        OpError("PLAN_STALE", {"reason": "tool_changed"}),
        OpError("PLAN_MISMATCH"),
        # A second preview is a new question, and nobody has answered that one.
        PREVIEW,
        # A second person or the page of arbora decides here.
        OpError("SELF_APPROVAL", {"reason": "another_approver_exists"}),
        OpError("POLICY_DENIED", {"reason": "local_page_required"}),
    ],
)
async def test_a_yes_covers_only_what_was_shown(asked, second):
    with pytest.raises(acp.RequestError) as refused:
        await asked.run("approvals.decide", PREVIEW, second)
    assert refused.value.data["reason"] == second.code
    assert len(asked.sent) == 2


async def test_a_refusal_without_a_preview_ends_at_once(asked):
    with pytest.raises(acp.RequestError):
        await asked.run("approvals.decide", OpError("SELF_APPROVAL", {}))
    assert len(asked.sent) == 1
