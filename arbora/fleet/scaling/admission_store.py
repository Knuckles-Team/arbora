"""Admission records of arbora itself, written by compare-and-set (ARBORA-CAPACITY-R750.757).

One entry per person and admission in ``capacity-admission``. The record
carries its own ``version``; the compare-and-set reads the stored entry version,
so two writers on one record are ordered by the engine.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from arbora.api.ops.person_records import PersonRecords
from arbora.fleet.scaling.admission import (
    HOLDING,
    AdmissionRecord,
    CapacityAdmissions,
    CapacityState,
)

__all__ = ["NAMESPACE", "KvAdmissionStore", "admissions_for"]

NAMESPACE = "capacity-admission"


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
    """The ``AdmissionStore`` over the records that arbora keeps about the caller."""

    def __init__(self, context: Any) -> None:
        self._records = PersonRecords(context, NAMESPACE)

    async def get(self, admission_id: str) -> AdmissionRecord | None:
        kept = await self._records.read(admission_id)
        return None if kept.value is None else _record_of(admission_id, kept.value)

    async def holding(self, endpoint: str) -> Sequence[AdmissionRecord]:
        every = (await self._records.each()).items()
        records = (_record_of(name, kept.value) for name, kept in every)
        return [r for r in records if r.endpoint == endpoint and r.state in HOLDING]

    async def put(self, record: AdmissionRecord, expected_version: int) -> bool:
        value = {
            "endpoint": record.endpoint,
            "class": record.klass,
            "requested": record.requested,
            "granted": record.granted,
            "state": record.state.value,
            "version": record.version,
        }
        # The entry is at version 0 when absent and one more per write.
        entry = expected_version + 1
        written = await self._records.swap(record.admission_id, value, entry)
        return written.value is not None


def admissions_for(context: Any) -> CapacityAdmissions:
    """The admission machine over what arbora keeps about the caller."""
    return CapacityAdmissions(KvAdmissionStore(context))
