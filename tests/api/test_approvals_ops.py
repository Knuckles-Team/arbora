"""The approval inbox reads and the decision write (ARBORA-OPS-R918.1, R918.3)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import approvals
from arbora.api.registry import AuditClass
from tests.api.approval_support import (
    EngineLeases,
    approval_check,
    person_context,
)

NOW = 1_000_000


PEOPLE = {"ed-1": ("editors", "finance"), "boss": ("legal",)}


def _now() -> int:
    return NOW


class _Leases(EngineLeases):
    """Engine leases plus the process's own record of what each item asks for."""

    def put(
        self,
        suffix: str,
        *,
        proposer: str = "agent-1",
        gate_class: str = "publishing",
        roles: tuple[str, ...] = ("editors",),
        expires: int = NOW + 60_000,
    ) -> str:
        lease_id = f"action_approval:{suffix}"
        grant = {
            "request_digest": f"digest-{suffix}",
            "op_id": "publish.post",
            "proposer": proposer,
            "proposer_kind": "service",
            "gate_class": gate_class,
            "approver_roles": list(roles),
        }
        self.rows[lease_id] = {
            "tenant": "tenant:one",
            "lease_id": lease_id,
            "kind": "action.approval",
            "status": "active",
            "revision": 1,
            "issued_at_ms": NOW - 1,
            "expires_at_ms": expires,
            "hard_expires_at_ms": expires,
            "grant": grant,
        }
        return lease_id

    def add(self, suffix: str, **item: Any) -> str:
        """An open item with the process's own record of what it asks for."""
        lease_id = self.put(suffix, **item)
        self.check.expected.rows[lease_id] = dict(self.rows[lease_id]["grant"])
        return lease_id


def _context(leases: _Leases, principal: str, *roles: str) -> Any:
    return person_context(leases, leases.check.host, principal, *roles)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def _list(context: Any, **params: Any) -> list[dict[str, Any]]:
    result = _run(
        approvals.handle_approvals_list(context, {"limit": 50, **params}, None)  # type: ignore[arg-type]
    )
    return result["items"]


# spec: ARBORA-OPS-R918.1
@pytest.mark.parametrize("status", [None, "pending"])
@pytest.mark.parametrize(
    "broken",
    [
        {"expires_at_ms": "soon"},
        {"hard_expires_at_ms": [1]},
        {"grant": {"approver_roles": 7}},
    ],
)
def test_a_damaged_item_hides_no_other(
    broken: dict[str, Any], status: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    leases = _Leases.checked(_now, PEOPLE)
    bad, good = leases.add("bad"), leases.add("good")
    leases.rows[bad].update(broken)
    editor = _context(leases, "ed-1", "editors")
    asked = {"limit": 50, **({"state": status} if status else {})}
    answer = _run(approvals.handle_approvals_list(editor, asked, None))  # type: ignore[arg-type]
    assert [item["approval_id"] for item in answer["items"]] == [good]
    assert answer["not_readable"] == 1 and bad in caplog.text
    counts = _run(approvals.handle_approvals_digest(editor, {"since_ms": 0}, None))  # type: ignore[arg-type]
    assert [row["pending"] for row in counts["by_class"]] == [1]


# spec: ARBORA-OPS-R918.1
def test_list_filters_by_gate_class_and_approver_role() -> None:
    leases = _Leases.checked(_now, PEOPLE)
    pub = leases.add("pub")
    money = leases.add("money", gate_class="money_movement", roles=("finance",))
    decided = leases.add("decided")
    by_nobody = leases.add("by-nobody")
    leases.rows[by_nobody].update(status="consumed", revision=2)
    unknown = leases.put("unknown")
    leases.add("late", expires=NOW - 1)
    leases.add("theirs", proposer="someone", roles=("legal",))
    editor = _context(leases, "ed-1", "editors", "finance")
    _decide(editor, decided)

    by_class = _list(editor, gate_class="money_movement")
    assert [i["approval_id"] for i in by_class] == [money]
    by_role = _list(editor, approver_role="editors", state="pending")
    # An open item nobody can verify is listed too: an approver denies it.
    assert [i["approval_id"] for i in by_role] == [pub, unknown]
    states = {i["approval_id"]: i["state"] for i in _list(editor)}
    assert states[pub] == "pending"
    assert states[decided] == "approved"
    # The state is the answer of the approval check, and it says how to go on.
    assert states[by_nobody] == states[unknown] == "not_verifiable"
    shown = _run(approvals.handle_approvals_get(editor, {"approval_id": unknown}, None))  # type: ignore[arg-type]
    assert shown["item"]["reason"] == "approval_not_verifiable"
    assert "ask again" in shown["item"]["next_step"]
    with pytest.raises(OperationRefused) as unclear:
        _decide(editor, unknown)
    assert unclear.value.details["reason"] == "approval_not_verifiable"
    assert _decide(editor, unknown, decision="denied")["changed"] is True
    assert states["action_approval:late"] == "expired"
    # An item whose role the caller lacks, from another proposer, is not listed.
    assert "action_approval:theirs" not in states
    # A proposer sees its own proposals without the approver role.
    own = _list(_context(leases, "agent-1"))
    assert {i["approval_id"] for i in own} >= {pub, money}
    got = _run(approvals.handle_approvals_get(editor, {"approval_id": pub}, None))  # type: ignore[arg-type]
    assert got["item"]["gate_class"] == "publishing"
    with pytest.raises(OperationRefused) as hidden:
        _run(
            approvals.handle_approvals_get(
                editor,
                {"approval_id": "action_approval:theirs"},
                None,  # type: ignore[arg-type]
            )
        )
    assert hidden.value.code == "NOT_FOUND"


def _decide(
    context: Any, approval_id: str, decision: str = "approved", **over: Any
) -> Any:
    params = {
        "approval_id": approval_id,
        "decision": decision,
        "plan_digest": over.pop("plan_digest", "digest-" + approval_id.split(":")[1]),
        "reason": "reviewed",
        **over,
    }
    return _run(approvals.handle_approvals_decide(context, params, None))  # type: ignore[arg-type]


@pytest.mark.spec("ARBORA-OPS-R009.18")
def test_of_two_people_who_decide_at_once_one_is_told_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    leases = _Leases.checked(_now, PEOPLE)
    item = leases.add("pub")
    real, both_read = _Leases.transition, asyncio.Barrier(2)

    async def together(view: _Leases, **asked: Any) -> Any:
        await both_read.wait()
        return await real(view, **asked)

    monkeypatch.setattr(EngineLeases, "transition", together)
    context = _context(leases, "ed-1", "editors")
    params = {"approval_id": item, "decision": "approved", "reason": "reviewed"}
    params["plan_digest"] = "digest-pub"

    async def two() -> list[Any]:
        ask = approvals.handle_approvals_decide
        return await asyncio.gather(
            *(ask(context, params, None) for _ in "ab"),  # type: ignore[arg-type]
            return_exceptions=True,
        )

    found = asyncio.run(two())
    refused = [one for one in found if isinstance(one, OperationRefused)]
    assert [one.code for one in refused] == ["REVISION_CONFLICT"]
    assert [one["changed"] for one in found if isinstance(one, dict)] == [True]


# spec: ARBORA-OPS-R918.3
# spec: ARBORA-IDENTITY-R019.7
def test_decide_refuses_self_approval_and_records_provenance() -> None:
    leases = _Leases.checked(_now, PEOPLE)
    item = leases.add("one", roles=("editors", "agents"))

    with pytest.raises(OperationRefused) as own:
        _decide(_context(leases, "agent-1", "agents"), item)
    assert own.value.code == "SELF_APPROVAL"
    with pytest.raises(OperationRefused) as digest:
        _decide(_context(leases, "ed-1", "editors"), item, plan_digest="other")
    assert digest.value.code == "PLAN_MISMATCH"
    with pytest.raises(OperationRefused) as role:
        _decide(_context(leases, "x-1", "intern"), item)
    assert role.value.code == "NOT_FOUND"  # no existence oracle
    assert leases.transitions == []

    approver = _context(leases, "ed-1", "editors")
    first = _decide(approver, item)
    assert first["changed"] is True
    assert first["item"]["state"] == "approved"
    assert leases.transitions[0]["to"] == "consumed"
    assert leases.transitions[0]["expected_revision"] == 1

    # A repeated decision changes nothing; the opposite decision is refused.
    again = _decide(approver, item)
    assert again["changed"] is False
    assert len(leases.transitions) == 1
    with pytest.raises(OperationRefused) as flipped:
        _decide(approver, item, decision="denied")
    assert flipped.value.code == "ALREADY_DECIDED"

    # The pipeline audits the write: its params digest binds item, digest,
    # decision and reason; the engine adds the approver and the time.
    decide = next(op for op in approvals.operations() if op.id == "approvals.decide")
    assert decide.audit is AuditClass.EVENT
    assert set(decide.params.model_fields) >= {
        "approval_id",
        "decision",
        "plan_digest",
        "reason",
    }


# spec: ARBORA-OPS-R918.3
def test_expired_item_refuses_decision_and_denial_revokes() -> None:
    leases = _Leases.checked(_now, PEOPLE)
    late = leases.add("late", expires=NOW - 1)
    with pytest.raises(OperationRefused) as expired:
        _decide(_context(leases, "ed-1", "editors"), late)
    assert expired.value.code == "PLAN_EXPIRED"
    fresh = leases.add("fresh")
    result = _decide(_context(leases, "ed-1", "editors"), fresh, decision="denied")
    assert result["item"]["state"] == "denied"
    assert leases.transitions[-1]["to"] == "revoked"


# spec: ARBORA-OPS-R918.4
def test_expired_item_refuses_consume_and_lists_expired() -> None:
    from arbora.api.invoke.plan import EgPlanStore, PlanBinding
    from arbora.api.invoke.plan_refusals import approval_id_for

    class Clock:
        now = NOW
        reads = 0

        def __call__(self) -> int:
            self.reads += 1
            return self.now

    clock = Clock()
    leases = EngineLeases(clock)
    store = EgPlanStore(
        SimpleNamespace(control_leases=leases), lease_kind="plan", clock_ms=clock
    )
    from arbora.api.invoke.gate_class import GateResolution

    gate = GateResolution("publishing", ("editors",), 30_000, "engine")
    binding = PlanBinding(
        "op", "d" * 64, "agent-1", "tenant:one", "r", "g", "write", "plan"
    )
    ref = _run(store.issue(binding, {"x": 1}, gate))
    item_id = approval_id_for(ref)

    clock.now = NOW + 30_001
    clock.reads = 0
    refusal = _run(store.consume(ref, binding))
    assert refusal is not None and refusal.code == "PLAN_EXPIRED"
    assert clock.reads == 1  # the clock is read once per consume
    assert leases.rows[ref]["status"] == "active" and leases.transitions == []

    async def reader(_op: str, _tenant: str) -> dict[str, Any]:
        return gate.as_grant()

    check = approval_check(leases, {"ed": ("editors",)}, gate=reader)
    editor = person_context(leases, check.host, "ed", "editors")
    listed = _run(approvals.handle_approvals_list(editor, {"limit": 50}, None))  # type: ignore[arg-type]
    assert {i["approval_id"]: i["state"] for i in listed["items"]}[item_id] == "expired"


@pytest.mark.spec("ARBORA-OPS-R918.1")
@pytest.mark.parametrize("wanted", [{}, {"state": "pending"}])
def test_an_open_item_behind_a_page_without_any_is_listed(
    wanted: dict[str, Any],
) -> None:
    """The engine ends a page after a number of records, whatever they are."""
    leases = _Leases.checked(_now, PEOPLE)
    first, second = leases.add("one"), leases.add("two")
    whole = leases.list

    async def in_pages(*, cursor: str | None = None, **asked: Any) -> dict[str, Any]:
        rows = (await whole(**asked))["leases"]
        pages: dict[str | None, tuple[list[Any], str | None]] = {
            None: ([], "a"),
            "a": (rows[:1], "b"),
            "b": ([], "c"),
            "c": (rows[1:], None),
        }
        found, after = pages[cursor]
        return {"leases": found, "next_cursor": after}

    editor = _context(leases, "ed-1", "editors")
    editor.client.control_leases.list = in_pages
    listed = _list(editor, **wanted)
    assert [item["approval_id"] for item in listed] == [first, second]
