"""The ports one process run binds: decision port, approval waiter, run evidence (ARBORA-OPS-R898.5).

The decision port sends ``Decide`` ``BranchSelect`` and ``DecisionTableEval`` to the engine as
the verified caller; arbora decides nothing about a branch or a decision table. The approval
waiter files one ordinary approval item for the step, which a person decides through
``approvals.decide``, and asks the one approval check until it has an answer
(ARBORA-OPS-R918.15). Time comes from the injected ``wait``, never the wall clock.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from typing import Any, Protocol

from arbora.access.approval_decision import length_delimited_digest
from arbora.access.approval_leases import APPROVAL_ID_PREFIX
from arbora.api.domain.processes.journal import RunKey
from arbora.run_origin import AGENT_RUN

Wait = Callable[[float], Awaitable[None]]


class ApprovalItems(Protocol):
    """Files an approval item and answers its verdict once there is one."""

    async def file(
        self,
        tenant: str,
        approval_id: str,
        grant: Mapping[str, Any],
        *,
        lifetime_ms: int,
    ) -> None: ...

    async def verdict(
        self, tenant: str, approval_id: str
    ) -> Mapping[str, Any] | None: ...


def step_approval_id(run: RunKey, step_id: str) -> str:
    """The one approval item of one step of one run."""
    digest = length_delimited_digest(run.tenant, run.owner, run.run_id, step_id)
    return f"{APPROVAL_ID_PREFIX}process:{digest}"


class StepApprovalWaiter:
    """The ``decided`` half of the harness ``ApprovalWaiter``: file the item, then ask."""

    def __init__(
        self,
        items: ApprovalItems,
        run: RunKey,
        plan_digest: str,
        wait: Wait,
        evidence: RunEvidence,
        *,
        poll_seconds: float = 1.0,
    ) -> None:
        self._items = items
        self._run = run
        self._plan_digest = plan_digest
        self._wait = wait
        self._evidence = evidence
        self._poll = poll_seconds

    async def decided(
        self,
        _run_id: str,
        task_id: str,
        approver_role: str,
        _plan_ref: str,
        *,
        timeout_s: int,
    ) -> Mapping[str, Any]:
        run = self._run
        approval_id = step_approval_id(run, task_id)
        await self._items.file(
            run.tenant,
            approval_id,
            {
                "request_digest": length_delimited_digest(self._plan_digest, task_id),
                "op_id": "process.run",
                "proposer": run.owner,
                "proposer_kind": run.owner_kind,
                "asked_over": AGENT_RUN,
                "approver_roles": [approver_role],
                "gate_class": "production_qa",
                "run_id": run.run_id,
                "step_id": task_id,
                "plan_digest": self._plan_digest,
            },
            lifetime_ms=timeout_s * 1000,
        )
        while True:
            verdict = await self._items.verdict(run.tenant, approval_id)
            if verdict is not None:
                self._evidence.approvals.append(
                    {"approval_id": approval_id, "step_id": task_id, **verdict}
                )
                return verdict
            await self._wait(self._poll)


class RunEvidence:
    """The record ids a run cites: each branch verdict and each decision record."""

    def __init__(self) -> None:
        self.branch_verdicts: list[str] = []
        self.decision_records: list[str] = []
        self.approvals: list[Mapping[str, Any]] = []

    def note(self, question: str, record_id: str) -> None:
        if not record_id:
            return
        target = (
            self.branch_verdicts
            if question == "BranchSelect"
            else self.decision_records
        )
        target.append(record_id)


def recording(
    port: Callable[[str, Mapping[str, Any], str], Awaitable[Any]],
    evidence: RunEvidence,
) -> Callable[[str, Mapping[str, Any], str], Awaitable[Any]]:
    """The decision port, noting each answered record id in the run evidence."""

    async def decide(question: str, payload: Mapping[str, Any], task_id: str) -> Any:
        verdict = await port(question, payload, task_id)
        evidence.note(question, str(getattr(verdict, "record_id", "") or ""))
        return verdict

    return decide


def process_host_ports(
    *,
    call: Callable[..., Awaitable[Mapping[str, Any]]],
    tenant: str,
    graph: str,
    schema_of: Callable[[str, str], Mapping[str, Any] | None] | None,
    items: ApprovalItems,
    run: RunKey,
    plan_digest: str,
    wait: Wait,
    evidence: RunEvidence,
) -> Any:
    """The ``HostPorts`` of one process run."""
    from arbora.api.domain.agent_host.host_port_adapters import (
        approval_waiter,
        bind_host_ports,
        decision_port,
    )

    waiter = StepApprovalWaiter(items, run, plan_digest, wait, evidence)

    async def approval(
        run_id: str, task_id: str, approver_role: str, timeout_s: int, plan_ref: str
    ) -> Any:
        decided = partial(waiter.decided, timeout_s=timeout_s)
        ask = approval_waiter(decided, wait)
        return await ask(run_id, task_id, approver_role, timeout_s, plan_ref)

    bound = bind_host_ports(
        decision=recording(
            decision_port(
                call,
                tenant_of=lambda _ref: tenant,
                schema_of=schema_of,
                graph_of=lambda _ref: graph,
            ),
            evidence,
        ),
        approval=approval,
    )
    return bound


__all__ = [
    "ApprovalItems",
    "RunEvidence",
    "StepApprovalWaiter",
    "process_host_ports",
    "recording",
    "step_approval_id",
]
