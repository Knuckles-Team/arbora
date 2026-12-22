"""Skill friction operations (ARBORA-OPS-R952)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import skills_friction
from tests.api._knowledge_support import NO_OP, caller_context, record_engine
from tests.api._served_support import RecordingEngine, person
from tests.test_served_operation_api import _call, served  # noqa: F401

REPORT = {
    "report_id": "rep1",
    "skill_ref": "skill:x@1",
    "skill_version": "1",
    "run_id": "r1",
    "tried": "a",
    "expected": "b",
    "happened": "c",
    "proposed_fix": None,
    "at_ms": 7,
}


@pytest.mark.spec("ARBORA-OPS-R952")
async def test_report_names_the_verified_caller_and_group_reads_forward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = record_engine(monkeypatch, skills_friction, {"ok": True})
    context = caller_context("knowledge:flag", "knowledge:curate")
    await skills_friction.handle_friction_report(context, REPORT, NO_OP)
    await skills_friction.handle_friction_group(
        context, {"skill_ref": "skill:x@1", "limit": None}, NO_OP
    )
    await skills_friction.handle_friction_get(context, {"group_ref": "g"}, NO_OP)
    report = sent[0][1]["report"]
    assert report["tenant_id"] == "tenant:one"
    assert report["reported_by"] == "person:one"
    assert "proposed_fix" not in report
    assert sent[1][1] == {"op": "group", "skill_ref": "skill:x@1"}
    assert sent[2][1] == {"op": "get", "group_ref": "g"}


@pytest.mark.spec("ARBORA-OPS-R952")
async def test_approving_needs_its_own_grant(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = record_engine(monkeypatch, skills_friction, {"ok": True})
    move = {"group_ref": "g", "to": "approved", "evidence_ref": None, "at_ms": 3}
    with pytest.raises(OperationRefused) as denied:
        await skills_friction.handle_friction_transition(
            caller_context("knowledge:curate"), move, NO_OP
        )
    assert denied.value.code == "POLICY_DENIED"
    assert sent == []
    await skills_friction.handle_friction_transition(
        caller_context("knowledge:curate", "knowledge:approve"), move, NO_OP
    )
    await skills_friction.handle_friction_transition(
        caller_context("knowledge:curate"), {**move, "to": "triaged"}, NO_OP
    )
    assert sent[0][1] == {
        "op": "transition",
        "transition": {"group_ref": "g", "to": "approved"},
        "at_ms": 3,
    }
    assert sent[1][1]["transition"]["to"] == "triaged"


_FRICTION_OPS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("skills.friction.report", REPORT),
    ("skills.friction.transition", {"group_ref": "g", "to": "triaged", "at_ms": 3}),
    ("skills.friction.group", {}),
    ("skills.friction.get", {"group_ref": "g"}),
)


@pytest.mark.spec("ARBORA-OPS-R952")
@pytest.mark.parametrize(("op_id", "params"), _FRICTION_OPS)
def test_friction_operations_refuse_a_caller_without_the_scope(
    op_id: str,
    params: dict[str, Any],
    served: Any,  # noqa: F811
) -> None:
    app, _client = served
    reply = _call(app, op_id, params, **{"Idempotency-Key": "k1"})
    assert reply.status_code == 403, reply.text
    assert reply.json()["error"]["code"] == "SCOPE_REQUIRED"


@pytest.mark.spec("ARBORA-OPS-R952")
@pytest.mark.parametrize(
    ("op_id", "params", "op"),
    (
        ("skills.friction.group", {}, "group"),
        ("skills.friction.get", {"group_ref": "g"}, "get"),
    ),
)
def test_friction_reads_are_served_to_a_caller_with_the_scope(
    op_id: str,
    params: dict[str, Any],
    op: str,
    served: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    app, client = served
    caller = person("one")
    engine = RecordingEngine().route(
        client,
        monkeypatch,
        {"FrictionReport": {"groups": []}},
        {"fixture-verified": replace(caller, roles=(*caller.roles, "knowledge:flag"))},
    )
    reply = _call(app, op_id, params)
    assert reply.status_code == 200, reply.text
    assert engine.names() == ["FrictionReport"]
    assert engine.calls[0][1]["op"]["op"] == op


class _Engine:
    """The engine's friction method: it groups reports by skill, most reports first."""

    def __init__(self) -> None:
        self.reports: list[dict[str, Any]] = []
        self.group_asks: list[dict[str, Any]] = []

    def friction(self, params: dict[str, Any], principal: str) -> Any:
        if params["op"]["op"] == "report":
            self.reports.append({**op_report(params), "seen_as": principal})
            return {"report_id": params["op"]["report"]["report_id"]}
        self.group_asks.append(op_ask(params))
        wanted = op_ask(params).get("skill_ref")
        counts: dict[str, set[str]] = {}
        tally: dict[str, int] = {}
        for report in self.reports:
            skill = report["skill_ref"]
            if wanted in (None, skill):
                tally[skill] = tally.get(skill, 0) + 1
                counts.setdefault(skill, set()).add(report["run_id"])
        ordered = sorted(tally, key=lambda skill: (-tally[skill], skill))
        limit = op_ask(params).get("limit") or len(ordered)
        return {
            "groups": [
                {
                    "skill_ref": skill,
                    "report_count": tally[skill],
                    "distinct_runs": len(counts[skill]),
                    "state": "reported",
                }
                for skill in ordered[:limit]
            ]
        }


def op_report(params: dict[str, Any]) -> dict[str, Any]:
    return dict(params["op"]["report"])


def op_ask(params: dict[str, Any]) -> dict[str, Any]:
    return dict(params["op"])


@pytest.mark.spec("ARBORA-OPS-R952")
def test_group_through_the_door_lists_groups_by_skill_most_reports_first(
    served: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three reports from two runs on one skill and one on another make two groups."""
    from tests.api._served_support import person, route_methods
    from tests.test_served_operation_api import _value

    app, client = served
    engine = _Engine()
    route_methods(
        client,
        {"FrictionReport": engine.friction},
        monkeypatch,
        {"fixture-verified": person("one", extra_scopes=("knowledge:flag",))},
    )
    filed = [("skill:b@1", "r1"), ("skill:a@1", "r1"), ("skill:a@1", "r2")]
    filed.append(("skill:a@1", "r2"))
    for index, (skill, run) in enumerate(filed):
        _value(
            _call(
                app,
                "skills.friction.report",
                {
                    **REPORT,
                    "report_id": f"rep{index}",
                    "skill_ref": skill,
                    "run_id": run,
                },
                **{"Idempotency-Key": f"k{index}"},
            )
        )
    assert {report["seen_as"] for report in engine.reports} == {"person:one"}
    groups = _value(_call(app, "skills.friction.group", {}))["groups"]
    assert [
        (g["skill_ref"], g["report_count"], g["distinct_runs"]) for g in groups
    ] == [
        ("skill:a@1", 3, 2),
        ("skill:b@1", 1, 1),
    ]
    one = _value(_call(app, "skills.friction.group", {"skill_ref": "skill:b@1"}))
    assert [g["skill_ref"] for g in one["groups"]] == ["skill:b@1"]
    assert engine.group_asks[1]["skill_ref"] == "skill:b@1"
