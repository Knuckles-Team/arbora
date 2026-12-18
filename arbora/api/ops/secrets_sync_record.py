"""The stored record of a ``secrets.sync`` run, readable back by run id (ARBORA-FLEET-R129.1).

A run is one record: its state, the lease it held and one state per key. It is kept in the
durable effect journal under a key made of the tenant and the run id (the plan reference the
run was confirmed under), so the run id the result names reads the same record back. The record
holds names and states only: no value is ever part of it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.audit import ReservationState
from arbora.api.invoke.pipeline import OperationRefused
from arbora.security.operation_result import OpError, OpResult

__all__ = ["read_run", "run_key", "store_run"]


def run_key(tenant: str, run_id: str) -> str:
    """The journal key of one run of one tenant."""
    return f"secrets-sync-run:{tenant}:{run_id}"


def _journal(context: Any) -> Any:
    services = getattr(context, "operation_services", None)
    journal = getattr(services, "effects", None)
    if journal is None or not callable(getattr(journal, "recorded", None)):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "the run record store is unavailable"}
        )
    return journal


def _record(
    run_id: str, service: str, run: Any, lease: Mapping[str, str]
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "service": service,
        "state": str(run.state),
        "lease": dict(lease),
        "keys": {key: str(state) for key, state in run.outcomes.items()},
    }


async def store_run(context: Any, run_id: str, service: str, run: Any) -> None:
    """Store the run record once; a record already stored under the run id is kept."""
    journal = _journal(context)
    lease = getattr(context, "plan_lease", None)
    record = _record(
        run_id,
        service,
        run,
        {} if lease is None else {"id": lease.id, "state": str(lease.state)},
    )
    key = run_key(str(context.caller.tenant), run_id)
    binding = hashlib.sha256(
        json.dumps([key, service], sort_keys=True).encode()
    ).hexdigest()
    reservation = await journal.reserve(key, binding)
    if reservation.state is ReservationState.ACQUIRED:
        await journal.complete(reservation.reference, OpResult(value=record))
        return
    if reservation.state is not ReservationState.COMPLETED:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "the run record could not be stored"}
        )


async def read_run(context: Any, run_id: str) -> dict[str, Any]:
    """The stored record of ``run_id``, or a typed refusal when no run was stored under it."""
    stored = await _journal(context).recorded(
        run_key(str(context.caller.tenant), run_id)
    )
    if isinstance(stored, OpResult) and isinstance(stored.value, dict):
        return dict(stored.value)
    if isinstance(stored, OpError):
        raise OperationRefused(stored.code, dict(stored.details))
    raise OperationRefused("NOT_FOUND", {"run_id": run_id})
