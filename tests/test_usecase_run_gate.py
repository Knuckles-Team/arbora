"""A use-case run passes the run machine at every phase of agents.plan_run (ARBORA-FLEET-R100.1)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.audit import EffectRow
from arbora.api.invoke.pipeline import OperationRefused, effect_key
from arbora.api.ops import plans
from arbora.api.ops.plans import PlanRunParams, handle_plan_run
from arbora.core.claims import params_digest
from arbora.security.operation_result import OpError, OpResult
from arbora.usecase.run_gate import KvRunStore, UsecaseRunGate
from arbora.usecase.runs import UsecaseRunRecord, UsecaseRunState
from tests.test_usecase_prompts import _catalogue

pytestmark = pytest.mark.spec("ARBORA-FLEET-R100.1")

S = UsecaseRunState
_NOW = 1_000_000


class MemoryRuns:
    """Run records with the compare-and-set of the real store, and the plan claims."""

    def __init__(self) -> None:
        self.records: dict[str, UsecaseRunRecord] = {}
        self.claims: dict[str, str] = {}
        self.yield_on_get = False

    async def get(self, context: Any, run_id: str) -> UsecaseRunRecord | None:
        record = self.records.get(run_id)
        if self.yield_on_get:
            await asyncio.sleep(0)  # let a second writer read the same revision
        return record

    async def put(self, context: Any, record: UsecaseRunRecord) -> UsecaseRunRecord:
        held = self.records.get(record.run_id)
        if (held.revision if held else 0) != record.revision:
            raise OperationRefused("REVISION_CONFLICT", {"run_id": record.run_id})
        stored = replace(record, revision=record.revision + 1)
        self.records[record.run_id] = stored
        return stored

    async def claim(self, context: Any, plan_ref: str, owner: str) -> bool:
        return self.claims.setdefault(plan_ref, owner) == owner


LINK_ARGUMENTS = {"ticket": "T-1"}
LINK_CALL = {"server": "code-mcp", "tool": "link_project", "arguments": LINK_ARGUMENTS}


#: What the engine stores for each fate of a plan.
STORED = {"active": "active", "revoked": "revoked"} | dict.fromkeys(
    ("done", "failed", "lost"), "consumed"
)


class Leases:
    """The engine's plan leases, and the journal rows of the calls that used one.

    The engine stores only that a lease was used. How the call ended (``done``,
    ``failed``, or ``lost`` with its process) is in the journal.
    """

    def __init__(self, **status: str) -> None:
        self.status = status
        self.grant: dict[str, Any] = {
            "op_id": "fleet.call",
            "params_digest": params_digest(LINK_CALL),
            "tenant": "tenant:one",
            "principal": "person",
        }

    async def look(self, key: str) -> EffectRow | None:
        ends: dict[str, Any] = {
            "done": OpResult({}),
            "failed": OpError("INTERNAL"),
            "lost": None,
        }
        for plan_ref, how in self.status.items():
            call = ("tenant:one", "person", "fleet.call", "plan", plan_ref)
            if how in ends and effect_key(*call) == key:
                return EffectRow(0, ends[how])
        return None

    async def get(self, *, tenant: str, lease_id: str) -> dict[str, Any] | None:
        status = self.status.get(lease_id)
        if status is None:
            return None
        return {
            "status": STORED[status],
            "hard_expires_at_ms": _NOW * 2,
            "revision": 1,
            "grant": self.grant,
        }


def _run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, leases: Leases
) -> tuple[Any, MemoryRuns]:
    catalogue = _catalogue(tmp_path, monkeypatch)
    runs = MemoryRuns()
    gate = UsecaseRunGate(catalogue, runs, now_ms=lambda: _NOW)
    context = SimpleNamespace(
        services={"usecase_runs": gate},
        caller=SimpleNamespace(tenant="tenant:one"),
        client=SimpleNamespace(control_leases=leases),
        operation_services=SimpleNamespace(effects=leases),
    )
    return context, runs


@pytest.fixture(autouse=True)
def _plan_runs_to_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    async def done(context: Any, parsed: PlanRunParams) -> dict[str, Any]:
        return {"value": {"run": {"status": "completed"}}}

    monkeypatch.setattr(plans, "_run_task_plan", done)


def _approval(plan_ref: str) -> dict[str, Any]:
    return {
        "approvals": [
            {"step": "link", "plan_ref": plan_ref, "arguments": LINK_ARGUMENTS}
        ]
    }


def _params(phase: int, **more: Any) -> dict[str, Any]:
    return {
        "plan": {},
        "run_id": "run-1",
        "case_id": "ticket-to-code",
        "phase": phase,
        **more,
    }


async def _refusal(context: Any, params: dict[str, Any]) -> str:
    with pytest.raises(OperationRefused) as refused:
        await handle_plan_run(context, params, None)  # type: ignore[arg-type]
    return refused.value.code


async def test_a_run_goes_through_its_phases_and_ends_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, runs = _run(tmp_path, monkeypatch, Leases(**{"plan:link": "done"}))
    assert await _refusal(context, _params(1)) == "USECASE_PHASE_OUT_OF_ORDER"
    await handle_plan_run(context, _params(0), None)  # type: ignore[arg-type]
    record = runs.records["run-1"]
    assert (record.state, record.phase) == (S.AWAITING_APPROVAL, 0)
    # Phase 1 holds the act step "link": without its approved plan it is refused.
    assert await _refusal(context, _params(1)) == "USECASE_APPROVAL_OPEN"
    approval = _approval("plan:link")
    await handle_plan_run(context, _params(1, **approval), None)  # type: ignore[arg-type]
    record = runs.records["run-1"]
    assert (record.state, record.phase) == (S.ANSWERED, 1)
    assert record.acts[1] == {"link": "plan:link"}
    assert await _refusal(context, _params(1)) == "USECASE_RUN_TRANSITION_ILLEGAL"


@pytest.mark.parametrize("status", ["failed", "revoked", "active"])
async def test_a_denied_or_lapsed_or_open_approval_does_not_open_the_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    context, runs = _run(tmp_path, monkeypatch, Leases(**{"plan:link": status}))
    await handle_plan_run(context, _params(0), None)  # type: ignore[arg-type]
    approval = _approval("plan:link")
    code = await _refusal(context, _params(1, **approval))
    if status == "active":
        assert code == "USECASE_APPROVAL_OPEN"
        assert runs.records["run-1"].state is S.AWAITING_APPROVAL
    else:
        assert code == "USECASE_APPROVAL_DENIED"
        assert runs.records["run-1"].state is S.REFUSED
        assert await _refusal(context, _params(0)) == "USECASE_APPROVAL_DENIED"


@pytest.mark.spec("ARBORA-OPS-R901.1")
async def test_an_approved_step_with_an_unknown_end_neither_opens_nor_ends_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    leases = Leases(**{"plan:link": "lost"})
    context, runs = _run(tmp_path, monkeypatch, leases)
    await handle_plan_run(context, _params(0), None)  # type: ignore[arg-type]
    approved = _params(1, **_approval("plan:link"))
    assert await _refusal(context, approved) == "INDETERMINATE"
    assert runs.records["run-1"].state is S.AWAITING_APPROVAL
    leases.status["plan:link"] = "done"  # the journal learned how it ended
    await handle_plan_run(context, approved, None)  # type: ignore[arg-type]
    assert runs.records["run-1"].state is S.ANSWERED


async def test_a_failed_plan_leaves_the_phase_to_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, runs = _run(tmp_path, monkeypatch, Leases())

    async def failed(context: Any, parsed: PlanRunParams) -> dict[str, Any]:
        return {"value": {"run": {"status": "failed"}}}

    monkeypatch.setattr(plans, "_run_task_plan", failed)
    await handle_plan_run(context, _params(0), None)  # type: ignore[arg-type]
    assert (runs.records["run-1"].state, runs.records["run-1"].phase) == (S.RUNNING, 0)


async def test_an_unknown_case_and_a_missing_gate_are_typed_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, _runs = _run(tmp_path, monkeypatch, Leases())
    unknown = {**_params(0), "case_id": "no-such-case"}
    assert await _refusal(context, unknown) == "USECASE_UNKNOWN"
    context.services.clear()
    assert await _refusal(context, _params(0)) == "USECASE_RUN_UNAVAILABLE"


def test_the_run_fields_come_together() -> None:
    with pytest.raises(ValueError, match="given together"):
        PlanRunParams.model_validate({"plan": {}, "run_id": "r"})
    PlanRunParams.model_validate({"plan": {}})


async def test_the_record_round_trips_and_a_stale_write_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.api.ops import memory
    from arbora.usecase.runs import open_run, usecase_run_plan

    kv: dict[str, tuple[int, Any]] = {}

    async def read(context: Any, params: Any, op: Any) -> dict[str, Any]:
        version, value = kv.get(f"{params['namespace']}/{params['key']}", (0, None))
        return {"value": {"found": version > 0, "value": value, "version": version}}

    async def write(context: Any, params: Any, op: Any) -> dict[str, Any]:
        key = f"{params['namespace']}/{params['key']}"
        version = kv.get(key, (0, None))[0]
        if version != params["expected_version"]:
            return {"value": {"swapped": False, "version": version}}
        kv[key] = (version + 1, params["value"])
        return {"value": {"swapped": True, "version": version + 1}}

    monkeypatch.setattr(memory, "handle_memory_read", read)
    monkeypatch.setattr(memory, "handle_memory_write", write)
    catalogue = _catalogue(tmp_path, monkeypatch)
    compiled = usecase_run_plan(catalogue, "ticket-to-code").compiled
    store = KvRunStore()
    assert await store.get(None, "run-9") is None
    first = await store.put(None, open_run("tenant:one", "run-9", compiled))
    assert first.revision == 1 and await store.get(None, "run-9") == first
    second = await store.put(None, first)
    with pytest.raises(OperationRefused) as stale:
        await store.put(None, first)  # a writer still holding revision 1
    assert stale.value.code == "REVISION_CONFLICT" and second.revision == 2
    assert await store.claim(None, "arbora_plan:x", "run-9/1/link")
    assert await store.claim(None, "arbora_plan:x", "run-9/1/link")
    assert not await store.claim(None, "arbora_plan:x", "run-8/1/link")


def test_every_phase_request_of_a_rendered_run_carries_its_run_and_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from arbora.usecase.prompts import render_usecase_directive

    case = _catalogue(tmp_path, monkeypatch).case("ticket-to-code")
    first, second = (render_usecase_directive(case) for _ in range(2))

    def requests(text: str) -> list[dict[str, Any]]:
        return [
            json.loads(line)
            for line in text.splitlines()
            if line.startswith('{"') and '"run_id"' in line
        ]

    one, two = requests(first), requests(second)
    assert [r["phase"] for r in one] == [0, 1]
    assert {r["case_id"] for r in one} == {"ticket-to-code"}
    assert len({r["run_id"] for r in one}) == 1
    assert one[0]["run_id"] != two[0]["run_id"]


async def test_a_lease_issued_for_another_call_or_tenant_or_run_is_unbound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, runs = _run(tmp_path, monkeypatch, Leases(**{"plan:link": "done"}))
    leases = context.client.control_leases
    await handle_plan_run(context, _params(0), None)  # type: ignore[arg-type]
    for grant in (
        {**leases.grant, "op_id": "memory.delete"},  # another operation
        {**leases.grant, "params_digest": params_digest({**LINK_CALL, "tool": "x"})},
        {**leases.grant, "tenant": "tenant:two"},
    ):
        leases.grant = grant
        assert await _refusal(context, _params(1, **_approval("plan:link"))) == (
            "USECASE_APPROVAL_UNBOUND"
        )
        assert runs.records["run-1"].state is S.AWAITING_APPROVAL
    # The same lease offered for the call it was issued for is accepted once...
    leases.grant = Leases().grant
    await handle_plan_run(context, _params(1, **_approval("plan:link")), None)  # type: ignore[arg-type]
    assert runs.records["run-1"].state is S.ANSWERED
    # ...and a second run cannot spend it.
    second = {**_params(0), "run_id": "run-2"}
    await handle_plan_run(context, second, None)  # type: ignore[arg-type]
    other = {**_params(1, **_approval("plan:link")), "run_id": "run-2"}
    assert await _refusal(context, other) == "USECASE_APPROVAL_UNBOUND"
    assert runs.records["run-2"].state is S.AWAITING_APPROVAL


async def test_a_second_concurrent_phase_writer_gets_a_revision_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, runs = _run(tmp_path, monkeypatch, Leases(**{"plan:link": "done"}))
    await handle_plan_run(context, _params(0), None)  # type: ignore[arg-type]
    runs.yield_on_get = True
    phase_one = _params(1, **_approval("plan:link"))
    outcomes = await asyncio.gather(
        handle_plan_run(context, phase_one, None),  # type: ignore[arg-type]
        handle_plan_run(context, phase_one, None),  # type: ignore[arg-type]
        return_exceptions=True,
    )
    refused = [o for o in outcomes if isinstance(o, OperationRefused)]
    assert [r.code for r in refused] == ["REVISION_CONFLICT"]
    assert len(outcomes) - len(refused) == 1
