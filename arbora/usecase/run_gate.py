"""The use-case run gate: the run machine in front of ``agents.plan_run`` (ARBORA-FLEET-R100.1).

``begin`` loads or opens the run record, reads the approval of the act steps the
phase holds from their plan leases (R901), fires the events they bring, admits
the phase and starts the run. ``settle`` records how the phase ended. The record
is the caller's own KV entry ``usecase-run/<run id>`` until the engine holds a
run node.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Protocol

from arbora.api.invoke.pipeline import OperationRefused, effect_key
from arbora.api.invoke.plan import PlanState
from arbora.api.invoke.plan_outcome import plan_outcome
from arbora.api.ops.usecase_phase import PhaseApproval, PhaseRequest
from arbora.core.claims import params_digest
from arbora.usecase.catalogue import UsecaseCatalogue
from arbora.usecase.runs import (
    USECASE_APPROVAL_OPEN,
    USECASE_APPROVAL_UNBOUND,
    USECASE_PHASE_OUT_OF_ORDER,
    UsecaseRunEvent,
    UsecaseRunRecord,
    UsecaseRunState,
    admit_phase,
    advance,
    open_run,
    usecase_run_plan,
)

__all__ = ["KvRunStore", "RunStore", "UsecaseRunGate"]

RUN_NAMESPACE = "usecase-run"
CLAIM_NAMESPACE = "usecase-run-plan"
#: The memory handlers never read their operation argument.
_NO_OP: Any = None
_S, _E = UsecaseRunState, UsecaseRunEvent


class RunStore(Protocol):
    """Where run records live, keyed by run id under the caller's tenant."""

    async def get(self, context: Any, run_id: str) -> UsecaseRunRecord | None: ...

    async def put(self, context: Any, record: UsecaseRunRecord) -> UsecaseRunRecord:
        """Write ``record`` if the stored entry is still at ``record.revision``.

        A stale writer is refused ``REVISION_CONFLICT``; the stored record stays.
        """
        ...

    async def claim(self, context: Any, plan_ref: str, owner: str) -> bool:
        """Bind a plan reference to one ``run/phase/step``; True if it is that owner's."""
        ...


class KvRunStore:
    """The run record in the caller's memory, under ``usecase-run/<run id>``."""

    async def get(self, context: Any, run_id: str) -> UsecaseRunRecord | None:
        from arbora.api.ops.memory import handle_memory_read

        answer = await handle_memory_read(
            context, {"namespace": RUN_NAMESPACE, "key": run_id}, _NO_OP
        )
        value = answer["value"]
        if not value["found"]:
            return None
        raw = value["value"]
        return UsecaseRunRecord(
            tenant=str(raw["tenant"]),
            run_id=run_id,
            case_id=str(raw["case_id"]),
            phases=int(raw["phases"]),
            state=UsecaseRunState(raw["state"]),
            phase=int(raw["phase"]),
            acts={
                int(k): {str(s): ref for s, ref in v.items()}
                for k, v in raw.get("acts", {}).items()
            },
            revision=int(value["version"]),
        )

    async def put(self, context: Any, record: UsecaseRunRecord) -> UsecaseRunRecord:
        from arbora.api.ops.memory import handle_memory_write

        answer = await handle_memory_write(
            context,
            {
                "namespace": RUN_NAMESPACE,
                "key": record.run_id,
                "value": {
                    "tenant": record.tenant,
                    "case_id": record.case_id,
                    "phases": record.phases,
                    "state": record.state.value,
                    "phase": record.phase,
                    "acts": {str(k): dict(v) for k, v in record.acts.items()},
                },
                # Version 0 is "only when absent"; a new record starts there.
                "expected_version": record.revision,
            },
            _NO_OP,
        )
        written = answer["value"]
        if not written["swapped"]:
            raise OperationRefused(
                "REVISION_CONFLICT",
                {"run_id": record.run_id, "expected": record.revision},
            )
        return replace(record, revision=int(written["version"]))

    async def claim(self, context: Any, plan_ref: str, owner: str) -> bool:
        from arbora.api.ops.memory import handle_memory_read, handle_memory_write

        key = plan_ref.removeprefix("arbora_plan:")
        written = await handle_memory_write(
            context,
            {
                "namespace": CLAIM_NAMESPACE,
                "key": key,
                "value": {"owner": owner},
                "expected_version": 0,
            },
            _NO_OP,
        )
        if written["value"]["swapped"]:
            return True
        held = await handle_memory_read(
            context, {"namespace": CLAIM_NAMESPACE, "key": key}, _NO_OP
        )
        return bool(held["value"]["value"].get("owner") == owner)


def _now_ms() -> int:
    return int(time.time() * 1000)


class UsecaseRunGate:
    """Admits each phase of a use-case run and records how it ended."""

    def __init__(
        self,
        catalogue: UsecaseCatalogue,
        store: RunStore | None = None,
        now_ms: Callable[[], int] = _now_ms,
    ) -> None:
        self._catalogue = catalogue
        self._store = store or KvRunStore()
        self._now_ms = now_ms

    async def begin(self, context: Any, request: PhaseRequest) -> None:
        record = await self._store.get(context, request.run_id)
        record = record or self._opened(context, request)
        if record.case_id != request.case_id:
            raise OperationRefused(
                "USECASE_UNKNOWN",
                {"run_id": request.run_id, "reason": "the run belongs to another case"},
            )
        record = await self._approved(context, record, request)
        admit_phase(record, request.phase)
        if record.state is _S.AWAITING_APPROVAL:
            record = advance(record, _E.APPROVAL_GRANTED)
        if record.state is _S.COMPILED:
            record = advance(record, _E.START)
        await self._store.put(context, record)

    async def settle(self, context: Any, request: PhaseRequest) -> None:
        record = await self._store.get(context, request.run_id)
        if record is None or record.state is not _S.RUNNING:
            return
        if record.phase != request.phase:
            return
        if record.phase >= record.phases - 1:
            event = _E.ANSWER
        elif record.acts.get(record.phase + 1):
            event = _E.APPROVAL_FILED
        else:
            event = _E.PHASE_DONE
        await self._store.put(context, advance(record, event))

    def _opened(self, context: Any, request: PhaseRequest) -> UsecaseRunRecord:
        if request.phase != 0:
            raise OperationRefused(
                USECASE_PHASE_OUT_OF_ORDER,
                {"run_id": request.run_id, "phase": request.phase, "expected": 0},
            )
        plan = usecase_run_plan(self._catalogue, request.case_id)
        return open_run(str(context.caller.tenant), request.run_id, plan.compiled)

    async def _approved(
        self, context: Any, record: UsecaseRunRecord, request: PhaseRequest
    ) -> UsecaseRunRecord:
        """Read each named plan lease; a done one is recorded, a lapsed one refuses the run."""
        if record.state is not _S.AWAITING_APPROVAL:
            return record
        held = dict(record.acts.get(request.phase, {}))
        event: UsecaseRunEvent | None = None
        for approval in request.approvals:
            if approval.step not in held:
                raise OperationRefused(
                    USECASE_APPROVAL_OPEN,
                    {"run_id": record.run_id, "step": approval.step},
                )
            lease = await self._lease(context, record, approval.plan_ref)
            await self._bind(context, record, request, approval, lease)
            state = await self._outcome(context, approval, lease)
            if state is PlanState.DONE:
                held[approval.step] = approval.plan_ref
            elif state is PlanState.FAILED:
                event = _E.APPROVAL_DENIED
            elif state is PlanState.EXPIRED:
                event = _E.APPROVAL_EXPIRED
        record = replace(record, acts={**record.acts, request.phase: held})
        if event is None:
            return record
        return await self._store.put(context, advance(record, event))

    async def _bind(
        self,
        context: Any,
        record: UsecaseRunRecord,
        request: PhaseRequest,
        approval: PhaseApproval,
        lease: Mapping[str, Any],
    ) -> None:
        """A lease counts for one step only: its call, its caller and its owner agree."""
        op_id, params = self._expected_call(record, request.phase, approval)
        grant = lease.get("grant")
        bound = (
            isinstance(grant, Mapping)
            and grant.get("op_id") == op_id
            and grant.get("params_digest") == params_digest(params)
            and grant.get("tenant") == record.tenant
        )
        owner = f"{record.run_id}/{request.phase}/{approval.step}"
        if not bound or not await self._store.claim(context, approval.plan_ref, owner):
            raise OperationRefused(
                USECASE_APPROVAL_UNBOUND,
                {
                    "run_id": record.run_id,
                    "phase": request.phase,
                    "step": approval.step,
                },
            )

    def _expected_call(
        self, record: UsecaseRunRecord, phase: int, approval: PhaseApproval
    ) -> tuple[str, Mapping[str, Any]]:
        """The served operation and arguments the case names for one act step."""
        compiled = usecase_run_plan(self._catalogue, record.case_id).compiled
        call = next(
            a["call"]
            for a in compiled["phases"][phase]["approvals"]
            if a["step"] == approval.step
        )
        if call["op"] != "fleet.call":
            return str(call["op"]), approval.arguments
        return "fleet.call", {
            "server": call["server"],
            "tool": call["tool"],
            "arguments": approval.arguments,
        }

    async def _outcome(
        self, context: Any, approval: PhaseApproval, lease: Mapping[str, Any]
    ) -> PlanState:
        """How the approved call ended; an unknown end neither opens nor ends the run."""
        grant = lease["grant"]  # its call is checked by ``_bind``
        key = effect_key(
            str(grant["tenant"]),
            str(grant["principal"]),
            str(grant["op_id"]),
            "plan",
            approval.plan_ref,
        )
        row = await context.operation_services.effects.look(key)
        state = plan_outcome(lease, row, self._now_ms())
        if state is PlanState.UNKNOWN:
            raise OperationRefused(
                "INDETERMINATE",
                {"step": approval.step, "reason": "outcome of the step is unknown"},
            )
        return state

    async def _lease(
        self, context: Any, record: UsecaseRunRecord, plan_ref: str
    ) -> Mapping[str, Any]:
        lease = await context.client.control_leases.get(
            tenant=record.tenant, lease_id=plan_ref
        )
        return lease if isinstance(lease, Mapping) else {}
