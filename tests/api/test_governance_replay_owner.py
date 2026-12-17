"""A retried spend, step admission or step report answers its first answer (ARBORA-OPS-R009.10).

``approvals.receipt.spend``, ``approvals.step.admit`` and ``approvals.step.report`` write
records the engine does not replay by key. Their replay owner is the durable effect journal,
which reserves the idempotency key, runs the handler once and answers every later call with
the same key from the stored first answer: the caller's own retry is never told the receipt
is already spent, and the effect never happens twice.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import invoke
from arbora.api.invoke.pipeline_services import (
    EXTERNAL_EFFECT_OPERATIONS,
    uncovered_write_operations,
)
from arbora.api.invoke.plan import EgPlanStore
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Registry, Surface
from tests.api._support import make_verified_caller
from tests.api.test_invoke_contract import (
    FixtureAudit,
    FixtureJournal,
    FixtureLeases,
    FixtureRuntime,
    InvokeServices,
    PolicyGate,
    RuntimeConfig,
)

PARAMS: dict[str, dict[str, Any]] = {
    "approvals.receipt.spend": {
        "approval_id": "approval:1",
        "operation": "market.order.confirm",
        "proposal_digest": "d1",
        "receipt_digest": "a" * 64,
    },
    "approvals.step.admit": {
        "playbook_id": "p1",
        "run_id": "r1",
        "server": "srv",
        "tool": "restart",
        "target": "svc",
    },
    "approvals.step.report": {"playbook_id": "p1", "run_id": "r1", "healthy": True},
}
REPLAYED = tuple(PARAMS)


@pytest.mark.spec("ARBORA-OPS-R009.10")
def test_each_declares_the_effect_journal_as_its_replay_owner() -> None:
    assert set(REPLAYED) <= set(EXTERNAL_EFFECT_OPERATIONS)
    assert not set(REPLAYED) & set(uncovered_write_operations(get_registry()))


class _Spending(FixtureRuntime):
    """The handler: the first spend lands, any later one is refused as already spent."""

    def __init__(self) -> None:
        super().__init__()
        self.spent = 0

    async def dispatch(self, op: Any, params: Any, context: Any) -> Any:
        self.calls.append((op, params, context))
        if self.spent:
            raise RuntimeError("PLAN_CONSUMED: the receipt is already spent")
        self.spent += 1
        return {"value": {"state": "spent"}}


@pytest.mark.spec("ARBORA-OPS-R009.10")
@pytest.mark.parametrize("op_id", REPLAYED)
def test_the_same_key_twice_answers_the_first_answer_and_effects_once(
    op_id: str,
) -> None:
    op = get_registry().get(op_id)
    assert op is not None
    runtime, audit, journal = _Spending(), FixtureAudit(), FixtureJournal()
    runtime.service_scopes = frozenset(op.executor_scopes)
    services = InvokeServices(
        registry=Registry([op]),
        runtime=runtime,
        plans=EgPlanStore(
            SimpleNamespace(control_leases=FixtureLeases()),
            lease_kind="fixture.plan",
            seal_key=b"x" * 32,
        ),
        policy_gate=PolicyGate("none"),
        audit_preflight=audit.reserve,
        audit_write=audit.write,
        effects=journal,
        external_effect_operations=frozenset({op_id}),
        config=RuntimeConfig(),
    )
    supplied = make_verified_caller(sorted(op.scopes)[0])(
        principal_kind="service", credential_kind="service"
    )
    params = PARAMS[op_id]

    def send() -> Any:
        return asyncio.run(
            invoke(
                op_id,
                params,
                supplied,
                Surface.MCP,
                services=services,
                idempotency_key="key:retry",
            )
        )

    first, again = send(), send()
    assert first.code == "OK", first
    assert again.code == first.code
    # The handler ran at most once: a retry never spends a second time or sees "spent".
    assert len(runtime.calls) == 1 and runtime.spent == 1
