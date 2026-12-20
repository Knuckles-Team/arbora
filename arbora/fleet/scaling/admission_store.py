"""Admission records in the caller's memory, written by compare-and-set (ARBORA-CAPACITY-R750.757).

One entry per admission under ``capacity-admission/<admission id>``. The record
carries its own ``version``; the compare-and-set reads the stored entry version,
so two writers on one record are ordered by the engine.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from arbora.fleet.scaling.admission import (
    HOLDING,
    AdmissionRecord,
    CapacityAdmissions,
    CapacityState,
)

__all__ = ["NAMESPACE", "KvAdmissionStore", "admissions_for"]

NAMESPACE = "capacity-admission"
_SCAN_LIMIT = 200
#: The memory handlers never read their operation argument.
_NO_OP: Any = None


def _record_of(admission_id: str, raw: Any) -> AdmissionRecord:
    return AdmissionRecord(
        admission_id=admission_id,
        endpoint=str(raw["endpoint"]),
        klass=str(raw["class"]),
        requested=int(raw["requested"]),
        granted=int(raw["granted"]),
        state=CapacityState(raw["state"]),
        version=int(raw["version"]),
    )


class KvAdmissionStore:
    """The ``AdmissionStore`` over the caller's own memory."""

    def __init__(self, context: Any) -> None:
        self._context = context

    async def get(self, admission_id: str) -> AdmissionRecord | None:
        from arbora.api.ops.memory import handle_memory_read

        answer = await handle_memory_read(
            self._context, {"namespace": NAMESPACE, "key": admission_id}, _NO_OP
        )
        value = answer["value"]
        return _record_of(admission_id, value["value"]) if value["found"] else None

    async def holding(self, endpoint: str) -> Sequence[AdmissionRecord]:
        from arbora.api.ops.memory import handle_memory_list

        page = await handle_memory_list(
            self._context, {"namespace": NAMESPACE, "limit": _SCAN_LIMIT}, _NO_OP
        )
        records = (
            _record_of(row["key"], row["value"]) for row in page["value"]["entries"]
        )
        return [r for r in records if r.endpoint == endpoint and r.state in HOLDING]

    async def put(self, record: AdmissionRecord, expected_version: int) -> bool:
        from arbora.api.ops.memory import handle_memory_write

        answer = await handle_memory_write(
            self._context,
            {
                "namespace": NAMESPACE,
                "key": record.admission_id,
                "value": {
                    "endpoint": record.endpoint,
                    "class": record.klass,
                    "requested": record.requested,
                    "granted": record.granted,
                    "state": record.state.value,
                    "version": record.version,
                },
                # The entry is at version 0 when absent and one more per write.
                "expected_version": expected_version + 1,
            },
            _NO_OP,
        )
        return bool(answer["value"]["swapped"])


def admissions_for(context: Any) -> CapacityAdmissions:
    """The admission machine over the caller's own records."""
    return CapacityAdmissions(KvAdmissionStore(context))
