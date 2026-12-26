"""One list of approvals asks each equal question once (ARBORA-HOST-R053.8)."""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.plan import EgPlanStore
from arbora.api.ops import approvals
from arbora.api.registry import Effect, Registry
from tests.api.approval_support import (
    EngineLeases,
    approval_check,
    no_gate,
    person_context,
)
from tests.api.test_approvals_served import PUBLISHING, _decide, _propose
from tests.api.test_invoke_contract import operation, setup_services

pytestmark = pytest.mark.spec("ARBORA-HOST-R053.8")

NOW = 5_000_000
PEOPLE = {"person:ed": ("editors",)}


class Rules:
    """The engine's rules, and how often each is asked."""

    def __init__(self) -> None:
        self.asked: Counter[str] = Counter()
        self.rule: Any = PUBLISHING
        self.fails = 0

    async def __call__(self, subject: str, _tenant: str) -> Any:
        self.asked[subject] += 1
        await asyncio.sleep(0)
        if self.fails:
            self.fails -= 1
            raise ConnectionError("no answer")
        return self.rule


def _stack(rules: Rules) -> tuple[Any, EngineLeases, Any]:
    leases = EngineLeases(lambda: NOW)
    services = setup_services(
        registry=Registry([operation(effect=Effect.DESTRUCTIVE)]),
        gate_reader=rules,
        external_effect_operations=frozenset(),
    )[0]
    check = approval_check(leases, PEOPLE, gate=rules, plan_lease_kind="fixture.plan")
    plans = EgPlanStore(
        SimpleNamespace(control_leases=leases),
        lease_kind="fixture.plan",
        seal_key=b"x" * 32,
        clock_ms=lambda: NOW,
        authority=check.authority,
        expected=lambda _tenant: check.expected,
    )
    services = replace(services, plans=plans, approvals=check.host)
    editor = person_context(leases, check.host, "person:ed", "editors")
    return services, leases, editor


def _states(context: Any) -> list[str]:
    read = approvals.handle_approvals_list(context, {"limit": 50}, None)  # type: ignore[arg-type]
    return [item["state"] for item in asyncio.run(read)["items"]]


def test_one_list_asks_for_each_rule_once_and_the_next_list_asks_again() -> None:
    rules = Rules()
    services, leases, editor = _stack(rules)
    refs = [_propose(services) for _ in range(6)]
    rules.asked.clear()
    assert _states(editor) == ["pending"] * 6
    one_list = dict(rules.asked)
    assert set(one_list.values()) == {1}

    rules.rule = {**PUBLISHING, "approver_roles": ["others"]}
    assert _states(editor) == ["not_verifiable"] * 6
    assert dict(rules.asked) == {subject: 2 for subject in one_list}

    rules.rule = PUBLISHING
    for ref in refs[:2]:  # each decision asks for itself
        before = rules.asked.total()
        _decide(leases, editor, ref)
        assert rules.asked.total() > before


def test_a_rule_that_could_not_be_read_is_asked_again_for_the_next_item() -> None:
    rules = Rules()
    services, _leases, editor = _stack(rules)
    for _ in range(4):
        _propose(services)
    rules.fails = 1
    assert sorted(_states(editor)) == ["not_verifiable"] + ["pending"] * 3


class Runs:
    def __init__(self) -> None:
        self.asked: Counter[str] = Counter()
        self.failed: set[str] = set()

    async def get(self, *, work_item_id: str, **_which: Any) -> dict[str, str]:
        self.asked[work_item_id] += 1
        await asyncio.sleep(0)
        failed = work_item_id in self.failed
        return {"status": "failed" if failed else "succeeded"}


def test_one_list_asks_for_each_run_once_and_the_next_list_asks_again() -> None:
    leases, runs = EngineLeases(lambda: NOW), Runs()
    check = approval_check(leases, PEOPLE, gate=no_gate, runs=runs)
    for n in range(6):
        grant = {
            "request_digest": f"digest-{n}",
            "proposer": "agent:one",
            "gate_class": "publishing",
            "approver_roles": ["editors"],
            "asked_by_run": f"run-{n % 2}",
        }
        issued = {"kind": "action.approval", "issued_at_ms": NOW - 1}
        ends = {"expires_at_ms": NOW + 9, "hard_expires_at_ms": NOW + 9}
        ids = {"tenant": "tenant:one", "lease_id": f"action_approval:{n}"}
        row = {**ids, **issued, **ends, "status": "active", "revision": 1}
        leases.rows[ids["lease_id"]] = {**row, "grant": grant}
        check.expected.rows[ids["lease_id"]] = dict(grant)
    editor = person_context(leases, check.host, "person:ed", "editors")
    assert _states(editor) == ["pending"] * 6
    assert runs.asked == {"run-0": 1, "run-1": 1}
    runs.failed.add("run-1")
    assert Counter(_states(editor)) == {"pending": 3, "not_verifiable": 3}
