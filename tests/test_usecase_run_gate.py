"""A use-case run passes the run machine at every phase of agents.plan_run (ARBORA-FLEET-R100.1)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import plans
from arbora.api.ops.plans import PlanRunParams, handle_plan_run
from arbora.usecase.run_gate import KvRunStore, UsecaseRunGate
from arbora.usecase.runs import UsecaseRunRecord, UsecaseRunState
from tests.test_usecase_prompts import _catalogue

pytestmark = pytest.mark.spec("ARBORA-FLEET-R100.1")

S = UsecaseRunState
_NOW = 1_000_000


class MemoryRuns:
    def __init__(self) -> None:
        self.records: dict[str, UsecaseRunRecord] = {}

    async def get(self, context: Any, run_id: str) -> UsecaseRunRecord | None:
        return self.records.get(run_id)

    async def put(self, context: Any, record: UsecaseRunRecord) -> None:
        self.records[record.run_id] = record


class Leases:
    """The engine's plan leases: plan reference to its stored status."""

    def __init__(self, **status: str) -> None:
        self.status = status

    async def get(self, *, tenant: str, lease_id: str) -> dict[str, Any] | None:
        status = self.status.get(lease_id)
        if status is None:
            return None
        return {"status": status, "hard_expires_at_ms": _NOW * 2, "revision": 1}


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
    )
    return context, runs


@pytest.fixture(autouse=True)
def _plan_runs_to_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    async def done(context: Any, parsed: PlanRunParams) -> dict[str, Any]:
        return {"value": {"run": {"status": "completed"}}}

    monkeypatch.setattr(plans, "_run_task_plan", done)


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
    approval = {"approvals": [{"step": "link", "plan_ref": "plan:link"}]}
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
    approval = {"approvals": [{"step": "link", "plan_ref": "plan:link"}]}
    code = await _refusal(context, _params(1, **approval))
    if status == "active":
        assert code == "USECASE_APPROVAL_OPEN"
        assert runs.records["run-1"].state is S.AWAITING_APPROVAL
    else:
        assert code == "USECASE_APPROVAL_DENIED"
        assert runs.records["run-1"].state is S.REFUSED
        assert await _refusal(context, _params(0)) == "USECASE_APPROVAL_DENIED"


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


async def test_the_record_round_trips_through_the_callers_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.api.ops import memory
    from arbora.usecase.runs import open_run

    kv: dict[str, Any] = {}

    async def read(context: Any, params: Any, op: Any) -> dict[str, Any]:
        value = kv.get(params["key"])
        return {"value": {"found": value is not None, "value": value}}

    async def write(context: Any, params: Any, op: Any) -> dict[str, Any]:
        kv[params["key"]] = params["value"]
        return {"value": {}}

    monkeypatch.setattr(memory, "handle_memory_read", read)
    monkeypatch.setattr(memory, "handle_memory_write", write)
    catalogue = _catalogue(tmp_path, monkeypatch)
    from arbora.usecase.runs import usecase_run_plan

    compiled = usecase_run_plan(catalogue, "ticket-to-code").compiled
    record = open_run("tenant:one", "run-9", compiled)
    store = KvRunStore()
    assert await store.get(None, "run-9") is None
    await store.put(None, record)
    assert await store.get(None, "run-9") == record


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
