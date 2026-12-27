"""An approval counts only when a person of the approver group decided it (real engine).

The engine is real, and so are the plan store, the approval items and the check. The other
party is an ordinary agent of the tenant with its own engine connection. Whatever it does to
an item, the gated plan or step stays refused.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.approval_decision import Way
from arbora.api.domain.processes.journal import RunKey
from arbora.api.domain.processes.run_ports import (
    RunEvidence,
    StepApprovalWaiter,
    step_approval_id,
)
from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.plan import (
    EgPlanStore,
    PlanBinding,
    approval_grant,
    deciding_gate,
)
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.ops.approval_host import Approvals
from arbora.api.ops.approval_ports import (
    ExpectedGrants,
    ProcessDecisionRecords,
    compose_approval_authority,
)
from arbora.identity.engine_admin import EngineIdentityAdmin
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _assumed,
    _close,
    _make_an_approver,
    _prepare,
    _read,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    IDP_ID,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]

GATE = GateResolution(
    gate_class="production_qa",
    approver_roles=("operator",),
    expires_in_ms=600_000,
    source="engine",
)


class _Leases:
    """The process identity's control leases, one connection per call."""

    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime

    def __getattr__(self, name: str) -> Any:
        async def call(**request: Any) -> Any:
            async with self._runtime.as_principal(PROCESS_SUBJECT, "kg:write") as who:
                return await getattr(who.control_leases, name)(**request)

        return call


async def _host(stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Any:
    """One tenant with one approver, its plan store and its approval check."""
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    await _make_an_approver(runtime)
    if not await ProcessDecisionRecords(runtime, TENANT_GRAPH).guarded(TENANT):
        monkeypatch.setattr(ProcessDecisionRecords, "guarded", _assumed)
    authority = compose_approval_authority(
        admin=EngineIdentityAdmin(graph=TENANT_GRAPH),
        runtime=runtime,
        service_claims=runtime.service_claims,
        graph=TENANT_GRAPH,
        config=SimpleNamespace(
            auth_jwt_issuer="set",
            auth_idp_id=IDP_ID,
            auth_approval_clients=[],
            oidc_client_id=None,
            identity_broker_client_id=None,
            arbora_auth_mode="external",
        ),
    )
    assert authority is not None
    leases = _Leases(runtime)

    async def gate(_op_id: str, _tenant: str) -> None:
        return None

    return SimpleNamespace(
        runtime=runtime,
        authority=authority,
        plans=EgPlanStore(
            SimpleNamespace(control_leases=leases),
            lease_kind="arbora.plan",
            authority=authority,
            expected=lambda tenant: ExpectedGrants.of(runtime, TENANT_GRAPH, tenant),
        ),
        items=Approvals(
            authority,
            leases=leases,
            plan_lease_kind="arbora.plan",
            gate_reader=gate,
            expected=lambda tenant: ExpectedGrants.of(runtime, TENANT_GRAPH, tenant),
        ),
    )


async def _step(stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    host = await _host(stack, monkeypatch)
    run = RunKey.of(TENANT, AGENT, "key-1", "service")
    item = step_approval_id(run, "ap")

    async def close(_seconds: float) -> None:
        await _close(host.runtime, AGENT, item)

    waiter = StepApprovalWaiter(host.items, run, "plan", close, RunEvidence())
    done = await waiter.decided(run.run_id, "ap", "operator", "plan", timeout_s=60)
    assert done["verdict"] == "reject"


async def _plan(stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    host = await _host(stack, monkeypatch)
    binding = PlanBinding(
        "host.remove", "d" * 64, AGENT, TENANT, "p", "r", "destructive", "plan"
    )
    binding = PlanBinding(**{**binding.as_grant(), "principal_kind": "service"})

    async def refusal_after(who: str, *, recorded: bool) -> Any:
        plan_ref = await host.plans.issue(binding, {}, GATE)
        item = approval_id_for(plan_ref)
        now = int(time.time() * 1000)
        if recorded:
            await host.authority.record(
                await _read(host.runtime, item),
                tenant=TENANT,
                subject=who,
                proposer=AGENT,
                gate=deciding_gate(binding, GATE),
                expected=approval_grant(plan_ref, binding, GATE),
                way=Way(mfa_at_ms=now),
                now_ms=now,
            )
        await _close(host.runtime, who, item)
        return await host.plans.consume(plan_ref, binding, gate=GATE)

    refused = await refusal_after(AGENT, recorded=False)
    assert refused is not None and refused.code == "APPROVAL_REQUIRED"
    assert await refusal_after(OWNER, recorded=True) is None


@pytest.mark.spec("ARBORA-OPS-R898.4")
@pytest.mark.spec("ARBORA-OPS-R918.3")
@pytest.mark.spec("ARBORA-OPS-R918.15")
@pytest.mark.parametrize("scenario", [_step, _plan])
def test_only_the_decision_of_an_approver_counts(
    scenario: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _engine_process() as stack:
        asyncio.run(scenario(stack, monkeypatch))
