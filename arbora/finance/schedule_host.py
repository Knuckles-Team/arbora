"""The production finance schedule host (ARBORA-DATA-MARKET-R002).

``arbora.finance.loop_body.FinanceLoopBody`` runs on the Loops worker and needs a host
for its engine reads and job doors. This is that host, over the worker's engine
``send``. Arbora holds no schedule state: a schedule entry is the engine node
``finance-schedule:<tenant>:<loop_id>``, the owner's delegation is an engine resource grant
on ``finance-delegation:<owner>`` read with ``CheckResourceAccess`` (written by
``finance.delegation.grant``), and every run claim is an engine receipt. ``last_run`` moves only by compare-and-set from the value
the body read, so a second worker cannot move it backwards.

Job doors: ``scan`` sends the entry's stored ``request`` to the engine ``signal_scan``;
``dca_due`` is closed in this release and refuses ``UNAVAILABLE`` with the reason
(ARBORA-DATA-MARKET-R006.1).
``backfill`` and ``explain`` call served operations (``ingest.run``, ``agents.run``) that
need a verified request context a worker does not hold, so they refuse ``UNAVAILABLE``
until the host binds them in ``jobs``. A door that is not bound never falls back.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import msgpack

from arbora.api.domain.finance.dca import DCA_CLOSED
from arbora.api.domain.finance.delegation import delegation_holds
from arbora.api.domain.finance.receipts import FinanceReceiptEngine, ServedReceiptEngine
from arbora.api.domain.finance.schedule import FinanceScheduleEntry
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.engine_calls import decode, node_rows

__all__ = [
    "EngineFinanceScheduleHost",
    "schedule_node_id",
]

Send = Callable[[str, dict[str, Any]], Awaitable[Any]]
#: One job door: the stored record and the occurrence key.
JobDoor = Callable[[Any, str], Awaitable[None]]


def schedule_node_id(tenant: str, loop_id: str) -> str:
    return f"finance-schedule:{tenant}:{loop_id}"


def _pack(value: Mapping[str, Any]) -> bytes:
    return msgpack.packb(dict(value), use_bin_type=True)


async def _dca_due(_record: Any, _occurrence_key: str) -> None:
    raise OperationRefused("UNAVAILABLE", {"reason": DCA_CLOSED})


class EngineFinanceScheduleHost:
    """The ``FinanceScheduleHost`` over the Loops worker's engine ``send``."""

    def __init__(
        self,
        send: Send,
        tenant: str,
        jobs: Mapping[str, JobDoor] | None = None,
        *,
        scheduler: str,
    ) -> None:
        self._send = send
        self._tenant = tenant
        self._scheduler = scheduler
        self._jobs: dict[str, JobDoor] = {
            "scan": self._scan,
            **(jobs or {}),
            "dca_due": _dca_due,
        }

    async def _node(self, node_id: str) -> dict[str, Any] | None:
        rows = node_rows(
            await self._send("GetNodePropertiesBatch", {"node_ids": [node_id]})
        )
        for found, props in rows:
            # A foreign node answers exactly like an absent one.
            if found == node_id and props.get("tenant_id") == self._tenant:
                return props
        return None

    async def record(self, loop_id: str) -> Any:
        props = await self._node(schedule_node_id(self._tenant, loop_id))
        if props is None:
            return None
        try:
            entry = FinanceScheduleEntry(
                tenant_id=self._tenant,
                owner=props["owner"],
                action=props["action"],
                timezone=props["timezone"],
                trigger=props["trigger"],
                idempotency_key=loop_id,
            )
            last_run = datetime.fromisoformat(props["last_run"])
        except (KeyError, ValueError):
            return None
        return SimpleNamespace(
            entry_id=loop_id,
            grant=str(props.get("grant", "")),
            last_run=last_run if last_run.tzinfo else last_run.replace(tzinfo=UTC),
            entry=entry,
            props=props,
        )

    async def owner_holds(self, record: Any) -> bool:
        """The engine's resource grant ledger decides; no local grant stands in."""
        return await delegation_holds(
            self._wire, self._scheduler, record.entry.owner, record.grant
        )

    def receipts(self, record: Any) -> FinanceReceiptEngine:
        return ServedReceiptEngine(self._send)

    async def run_job(self, record: Any, occurrence_key: str) -> None:
        door = self._jobs.get(record.entry.action)
        if door is None:
            raise OperationRefused(
                "UNAVAILABLE",
                {"reason": f"the {record.entry.action} job door is not bound"},
            )
        await door(record, occurrence_key)

    async def mark_run(self, record: Any, last_run: datetime) -> None:
        await self._send(
            "CompareAndSetNodeFields",
            {
                "node_id": schedule_node_id(self._tenant, record.entry_id),
                "conditions_msgpack": _pack({"last_run": record.props["last_run"]}),
                "updates_msgpack": _pack({"last_run": last_run.isoformat()}),
            },
        )

    async def _scan(self, record: Any, occurrence_key: str) -> None:
        request = record.props.get("request")
        if not isinstance(request, Mapping):
            raise OperationRefused("INVALID_ARGUMENT", {"field": "request"})
        await self._send(
            "FinanceMarket", {"op": {"op": "signal_scan", "request": dict(request)}}
        )

    async def _wire(self, method: str, params: dict[str, Any]) -> Any:
        return decode(await self._send(method, params))
