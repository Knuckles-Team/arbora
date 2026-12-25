"""Process runs keep their own journal and wait on ordinary approval items (R898.4, R898.7)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from arbora.api.domain.processes.journal import RunJournal, RunKey
from arbora.api.domain.processes.run_ports import (
    RunEvidence,
    StepApprovalWaiter,
    step_approval_id,
)
from arbora.api.ops.approvals import handle_approvals_decide
from tests.api.approval_support import EngineLeases, approval_check, person_context
from tests.processes._support import Journal, no_gate

TENANT = "tenant:one"
RUN = RunKey.of(TENANT, "person:one", "key-1", "human")


class _Host:
    """One approval check over two people of the finance group and one step that waits."""

    def __init__(self) -> None:
        self.now = 1_800_000_000_000
        self.leases = EngineLeases(lambda: self.now)
        people = {
            "person:one": ("role:finance",),
            "person:two": ("role:finance",),
            "person:three": ("role:other",),
        }
        self.check = approval_check(self.leases, people, gate=no_gate)
        self.evidence = RunEvidence()
        self.item = step_approval_id(RUN, "ap")

    async def decide(self, who: str, decision: str, role: str = "role:finance") -> Any:
        self.now += 10
        context = person_context(self.leases, self.check.host, who, role)
        digest = self.leases.rows[self.item]["grant"]["request_digest"]
        params = {"approval_id": self.item, "decision": decision, "plan_digest": digest}
        params["reason"] = "ok"
        return await handle_approvals_decide(context, params, None)  # type: ignore[arg-type]

    async def step(self, on_wait: Callable[[], Any], timeout_s: int = 30) -> Any:
        async def wait(_seconds: float) -> None:
            await on_wait()

        waiter = StepApprovalWaiter(
            self.check.host, RUN, "sha256:plan", wait, self.evidence
        )
        return await waiter.decided(
            RUN.run_id, "ap", "role:finance", "plan", timeout_s=timeout_s
        )


@pytest.mark.spec("ARBORA-OPS-R898.4")
@pytest.mark.parametrize(
    ("decision", "verdict"), [("approved", "approve"), ("denied", "reject")]
)
async def test_a_step_waits_for_the_decision_of_another_person(
    decision: str, verdict: str
) -> None:
    host = _Host()
    done = await host.step(lambda: host.decide("person:two", decision))
    assert done["verdict"] == verdict
    if verdict == "approve":
        assert (done["approver"], done["decided_at_ms"]) == ("person:two", host.now)
    assert [row["step_id"] for row in host.evidence.approvals] == ["ap"]
    grant = host.leases.rows[host.item]["grant"]
    assert (grant["proposer"], grant["approver_roles"]) == (
        "person:one",
        ["role:finance"],
    )


@pytest.mark.spec("ARBORA-OPS-R898.4")
async def test_the_starter_and_a_person_without_the_role_decide_nothing() -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    host = _Host()
    codes: list[str] = []

    async def attempt() -> None:
        for who, role in (("person:one", "role:finance"), ("person:three", "x")):
            with pytest.raises(OperationRefused) as refused:
                await host.decide(who, "approved", role)
            codes.append(refused.value.code)
        await host.decide("person:two", "approved")

    assert (await host.step(attempt))["approver"] == "person:two"
    assert codes == ["SELF_APPROVAL", "NOT_FOUND"]


@pytest.mark.spec("ARBORA-OPS-R898.4")
@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_a_closed_item_without_a_counting_decision_is_a_rejection() -> None:
    host = _Host()

    async def close() -> None:
        await host.leases.by("person:two").transition(
            tenant=TENANT, lease_id=host.item, expected_revision=1, to="consumed"
        )

    done = await host.step(close)
    assert (done["verdict"], done["reason"]) == ("reject", "decider_unknown")


@pytest.mark.spec("ARBORA-OPS-R898.4")
async def test_an_unanswered_step_times_out() -> None:
    host = _Host()

    async def pass_time() -> None:
        host.now += 31_000

    assert (await host.step(pass_time))["verdict"] == "timeout"


@pytest.mark.spec("ARBORA-OPS-R898.5")
def test_a_run_belongs_to_its_tenant_and_its_starter() -> None:
    same = RunKey.of(TENANT, "person:one", "key-1", "human")
    assert same == RUN
    others = [
        RunKey.of(TENANT, "person:two", "key-1"),
        RunKey.of("tenant:two", "person:one", "key-1"),
        RunKey.of("tenant:oneperson:", "one", "key-1"),
    ]
    assert len({RUN.run_id, *(run.run_id for run in others)}) == 4


@pytest.mark.spec("ARBORA-OPS-R898.7")
async def test_the_journal_cites_plan_verdicts_and_approver() -> None:
    engine = Journal()
    journal = RunJournal(engine)
    await journal.begin(
        RUN,
        plan_digest="sha256:plan",
        workflow_id="wf",
        version=2,
        binding_sources={"s2": "graph", "s1": "relevance"},
    )
    approval = {"step_id": "ap", "verdict": "approve", "approver": "person:two"}
    await journal.settle(
        RUN,
        status="completed",
        end_reason="COMPLETED",
        branch_verdicts=["rec:branch"],
        decision_records=["rec:table"],
        approvals=[approval],
    )
    # A second entry of the same name changes nothing.
    await journal.settle(RUN, status="failed", end_reason="RUN_FAILED")
    evidence = await journal.evidence(RUN)
    run, settled = evidence["run"], evidence["settled"]
    assert (run["plan_digest"], run["workflow_id"]) == ("sha256:plan", "wf")
    assert run["binding_sources"] == {"s1": "relevance", "s2": "graph"}
    assert (settled["status"], settled["approvals"]) == ("completed", [approval])
    assert settled["end_reason"] == "COMPLETED"
    assert settled["branch_verdicts"] == ["rec:branch"]
    assert settled["decision_records"] == ["rec:table"]
    # Every record is a stored engine row that names its tenant and its starter.
    rows = [json.loads(value) for _version, value in engine.rows.values()]
    assert {(r["tenant"], r["owner"]) for r in rows} == {(TENANT, "person:one")}
    # For anyone else the run does not exist.
    other = RunKey(TENANT, "person:two", RUN.run_id)
    assert await journal.evidence(other) == {"run": None, "settled": None}


@pytest.mark.spec("ARBORA-A2A-R038.1")
async def test_the_steps_of_a_run_are_kept_once_for_its_starter() -> None:
    journal = RunJournal(Journal())
    assert await journal.steps(RUN, "1") is None
    first = {"a": {"status": "completed", "output": "done"}}
    await journal.keep_steps(RUN, attempt="1", end_reason="TIME_USED_UP", tasks=first)
    await journal.keep_steps(RUN, attempt="1", end_reason="RUN_FAILED", tasks={})
    kept = await journal.steps(RUN, "1")
    assert kept is not None
    assert (kept["end_reason"], kept["tasks"]) == ("TIME_USED_UP", first)
    assert await journal.steps(RunKey(TENANT, "person:two", RUN.run_id), "1") is None
