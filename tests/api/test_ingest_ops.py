"""Focused authority tests for the ingest runner facade.

Covers ARBORA-OPS-R020.1 (source sync) and ARBORA-OPS-R020.2 (repository
indexing, source list/status).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.ingest.service import (
    IngestIndexReceipt,
    IngestJobInventory,
    IngestJobRecord,
    IngestPackInventory,
    IngestPackRecord,
    IngestSourceInventory,
    IngestSourceRecord,
    IngestSourceState,
    IngestSyncMode,
    IngestSyncReceipt,
    job_value,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.ingest import (
    get_drift,
    get_job_status,
    get_source_status,
    index_repository,
    list_packs,
    list_sources,
    operations,
    sync_source,
)


class _FakeRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str]] = []
        self.index_calls: list[tuple[str, str, str]] = []
        self.list_calls: list[str] = []
        self.status_calls: list[tuple[str, str]] = []
        self.pack_calls: list[str] = []
        self.job_calls: list[tuple[str, str]] = []

    async def sync_source(
        self,
        *,
        tenant: str,
        source_id: str,
        mode: IngestSyncMode,
        idempotency_key: str,
        caller: object = None,
    ) -> IngestSyncReceipt:
        self.calls.append((tenant, source_id, mode, idempotency_key))
        return IngestSyncReceipt(
            job_id="job-1",
            source_id=source_id,
            tenant=tenant,
            mode=mode,
            status="queued",
        )

    async def index_repository(
        self, *, tenant: str, repo_id: str, idempotency_key: str
    ) -> IngestIndexReceipt:
        self.index_calls.append((tenant, repo_id, idempotency_key))
        return IngestIndexReceipt(
            job_id="job-2", repo_id=repo_id, tenant=tenant, status="queued"
        )

    async def list_sources(
        self, *, tenant: str, caller: object = None
    ) -> IngestSourceInventory:
        self.list_calls.append(tenant)
        return IngestSourceInventory(
            sources=(
                IngestSourceRecord(
                    source_id="src-1", tenant=tenant, state=IngestSourceState("active")
                ),
            )
        )

    async def get_source_status(
        self, *, tenant: str, source_id: str, caller: object = None
    ) -> IngestSourceRecord:
        self.status_calls.append((tenant, source_id))
        return IngestSourceRecord(
            source_id=source_id, tenant=tenant, state=IngestSourceState("active")
        )

    async def list_packs(
        self, *, tenant: str, caller: object = None
    ) -> IngestPackInventory:
        self.pack_calls.append(tenant)
        return IngestPackInventory(
            packs=(
                IngestPackRecord(
                    pack_id="pack-1", tenant=tenant, state=IngestSourceState("active")
                ),
            )
        )

    async def get_job_status(self, *, tenant: str, job_id: str) -> IngestJobRecord:
        self.job_calls.append((tenant, job_id))
        return IngestJobRecord(
            job_id=job_id, tenant=tenant, status="running", kind="sync"
        )


def _context(*, runner: object | None, idempotency_key: str | None = "idem-1"):
    caller = SimpleNamespace(tenant="tenant-a", principal="caller-a")
    services = {} if runner is None else {"ingest_runner": runner}
    return SimpleNamespace(
        caller=caller, services=services, idempotency_key=idempotency_key
    )


@pytest.mark.spec("ARBORA-OPS-R020.1")
async def test_sync_returns_a_durable_job_receipt() -> None:
    runner = _FakeRunner()
    context = _context(runner=runner)
    result = await sync_source(
        context, {"source_id": "src-1", "mode": "incremental"}, None
    )
    assert result == {
        "value": {
            "job_id": "job-1",
            "source_id": "src-1",
            "tenant": "tenant-a",
            "mode": "incremental",
            "status": "queued",
        }
    }
    assert runner.calls == [("tenant-a", "src-1", "incremental", "idem-1")]


@pytest.mark.spec("ARBORA-OPS-R020.1")
async def test_sync_fails_closed_with_unavailable_when_runner_not_composed() -> None:
    context = _context(runner=None)
    with pytest.raises(OperationRefused) as excinfo:
        await sync_source(context, {"source_id": "src-1", "mode": "incremental"}, None)
    assert excinfo.value.code == "UNAVAILABLE"


async def test_sync_requires_an_idempotency_key() -> None:
    context = _context(runner=_FakeRunner(), idempotency_key=None)
    with pytest.raises(ValueError, match="Idempotency-Key"):
        await sync_source(context, {"source_id": "src-1", "mode": "incremental"}, None)


def test_operation_declares_the_write_scope_and_audit_class() -> None:
    ops = {op.id: op for op in operations()}
    op = ops["ingest.sources.sync"]
    assert op.scopes == frozenset({"ingest:write", "work:submit"})
    assert op.audit.value == "event"
    assert op.idempotency.value == "key_required"


@pytest.mark.spec("ARBORA-OPS-R020.2")
async def test_index_returns_a_durable_job_receipt() -> None:
    runner = _FakeRunner()
    context = _context(runner=runner)
    result = await index_repository(context, {"repo_id": "repo-1"}, None)
    assert result == {
        "value": {
            "job_id": "job-2",
            "repo_id": "repo-1",
            "tenant": "tenant-a",
            "status": "queued",
        }
    }
    assert runner.index_calls == [("tenant-a", "repo-1", "idem-1")]


@pytest.mark.spec("ARBORA-OPS-R020.2")
async def test_index_fails_closed_with_unavailable_when_runner_not_composed() -> None:
    context = _context(runner=None)
    with pytest.raises(OperationRefused) as excinfo:
        await index_repository(context, {"repo_id": "repo-1"}, None)
    assert excinfo.value.code == "UNAVAILABLE"


async def test_index_requires_an_idempotency_key() -> None:
    context = _context(runner=_FakeRunner(), idempotency_key=None)
    with pytest.raises(ValueError, match="Idempotency-Key"):
        await index_repository(context, {"repo_id": "repo-1"}, None)


@pytest.mark.spec("ARBORA-OPS-R020.2")
async def test_list_sources_returns_the_tenant_inventory() -> None:
    runner = _FakeRunner()
    context = _context(runner=runner)
    result = await list_sources(context, {}, None)
    assert result == {
        "value": {
            "sources": [
                {"source_id": "src-1", "tenant": "tenant-a", "state": "active"}
            ],
            "unavailable": [],
        }
    }
    assert runner.list_calls == ["tenant-a"]


@pytest.mark.spec("ARBORA-OPS-R020.2")
async def test_list_sources_fails_closed_with_unavailable_when_runner_not_composed() -> (
    None
):
    context = _context(runner=None)
    with pytest.raises(OperationRefused) as excinfo:
        await list_sources(context, {}, None)
    assert excinfo.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R020.2")
async def test_source_status_returns_the_current_record() -> None:
    runner = _FakeRunner()
    context = _context(runner=runner)
    result = await get_source_status(context, {"source_id": "src-1"}, None)
    assert result == {
        "value": {"source_id": "src-1", "tenant": "tenant-a", "state": "active"}
    }
    assert runner.status_calls == [("tenant-a", "src-1")]


@pytest.mark.spec("ARBORA-OPS-R020.2")
async def test_source_status_fails_closed_with_unavailable_when_runner_not_composed() -> (
    None
):
    context = _context(runner=None)
    with pytest.raises(OperationRefused) as excinfo:
        await get_source_status(context, {"source_id": "src-1"}, None)
    assert excinfo.value.code == "UNAVAILABLE"


def test_index_operation_declares_the_write_scope_and_audit_class() -> None:
    ops = {op.id: op for op in operations()}
    op = ops["ingest.repositories.index"]
    assert op.scopes == frozenset({"ingest:write"})
    assert op.audit.value == "event"
    assert op.idempotency.value == "key_required"


def test_source_inventory_operations_declare_the_read_scope() -> None:
    ops = {op.id: op for op in operations()}
    for op_id in ("ingest.sources.list", "ingest.sources.status"):
        op = ops[op_id]
        assert op.scopes == frozenset({"ingest:read"})
        assert op.effect.value == "read"


@pytest.mark.spec("ARBORA-OPS-R020.3.1.1")
async def test_list_packs_returns_the_tenant_inventory() -> None:
    runner = _FakeRunner()
    result = await list_packs(_context(runner=runner), {}, None)
    assert result == {
        "value": {
            "packs": [
                {
                    "pack_id": "pack-1",
                    "tenant": "tenant-a",
                    "state": "active",
                    "connector_state": None,
                }
            ],
            "unavailable": [],
        }
    }
    assert runner.pack_calls == ["tenant-a"]


@pytest.mark.spec("ARBORA-OPS-R020.3.1.1")
async def test_list_packs_fails_closed_with_unavailable_when_runner_not_composed() -> (
    None
):
    with pytest.raises(OperationRefused) as excinfo:
        await list_packs(_context(runner=None), {}, None)
    assert excinfo.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R020.3.1.1")
def test_packs_list_operation_declares_the_read_scope() -> None:
    op = {op.id: op for op in operations()}["ingest.packs.list"]
    assert op.scopes == frozenset({"ingest:read"})
    assert op.effect.value == "read"


@pytest.mark.spec("ARBORA-OPS-R020.3.1.2")
async def test_job_status_reports_durable_job_state() -> None:
    runner = _FakeRunner()
    result = await get_job_status(_context(runner=runner), {"job_id": "job-9"}, None)
    assert result == {
        "value": {
            "job_id": "job-9",
            "kind": "sync",
            "state": "running",
            "created_at_ms": None,
            "finished_at_ms": None,
        }
    }
    assert runner.job_calls == [("tenant-a", "job-9")]


@pytest.mark.spec("ARBORA-OPS-R020.3.1.2")
async def test_job_status_fails_closed_with_unavailable_when_runner_not_composed() -> (
    None
):
    with pytest.raises(OperationRefused) as excinfo:
        await get_job_status(_context(runner=None), {"job_id": "job-9"}, None)
    assert excinfo.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R020.3.1.2")
def test_jobs_status_operation_declares_the_read_scope() -> None:
    op = {op.id: op for op in operations()}["ingest.jobs.status"]
    assert op.scopes == frozenset({"ingest:read"})
    assert op.effect.value == "read"


@pytest.mark.spec("ARBORA-OPS-R971")
async def test_job_records_carry_closed_state_kind_and_times() -> None:
    from arbora.api.ops.ingest import IngestJobsListResult, IngestJobStatusResult
    from arbora.ingest.connector_sources import (
        SOURCE_SYNC_KIND,
        SUBMISSION_KIND,
        ConnectorIngestRunner,
    )

    def item(kind: str, status: str, **extra: object) -> dict[str, object]:
        return {
            "work_item_id": f"job-{status}-{kind[-4:]}",
            "kind": kind,
            "status": status,
            "created_at_ms": 100,
            "updated_at_ms": 250,
            **extra,
        }

    rows = [
        item(SOURCE_SYNC_KIND, "ready", metadata={"source_id": "srv/stream"}),
        item(SOURCE_SYNC_KIND, "leased", metadata={"source_id": "srv/stream"}),
        item(SOURCE_SYNC_KIND, "succeeded", metadata={"source_id": "srv/stream"}),
        item(
            SUBMISSION_KIND,
            "failed",
            metadata={"submission_kind": "ingest_url", "target": "https://x.test/a"},
        ),
    ]
    records = [
        ConnectorIngestRunner._job_record("tenant-a", str(r["work_item_id"]), r)
        for r in rows
    ]
    page = IngestJobInventory(jobs=tuple(records), next_cursor="n")
    values = [job_value(r) for r in records]
    assert [v["state"] for v in values] == ["queued", "running", "completed", "failed"]
    assert [v["kind"] for v in values] == ["sync", "sync", "sync", "ingest_url"]
    assert [v["source_id"] for v in values] == [
        "srv/stream",
        "srv/stream",
        "srv/stream",
        "https://x.test/a",
    ]
    # finished_at_ms is null until the job is completed or failed.
    assert [v["finished_at_ms"] for v in values] == [None, None, 250, 250]
    assert all(v["created_at_ms"] == 100 for v in values)
    assert all(
        set(v)
        == {"job_id", "source_id", "kind", "state", "created_at_ms", "finished_at_ms"}
        for v in values
    )
    listed = IngestJobsListResult.model_validate(
        {"value": {"jobs": values, "next_cursor": page.next_cursor}}
    )
    assert len(listed.value.jobs) == 4
    IngestJobStatusResult.model_validate({"value": values[0]})
    new = IngestJobStatusResult.model_validate(
        {"value": {**values[0], "state": "ready"}}
    )
    assert new.value.state == "unknown"
    assert new.value.unknown_words == {"state": "ready"}
    with pytest.raises(ValueError):
        IngestJobStatusResult.model_validate({"value": {**values[0], "extra": 1}})


@pytest.mark.spec("ARBORA-OPS-R972")
async def test_drift_class_vocabulary_and_quarantine_list_carry_reason_without_payload() -> (
    None
):
    from arbora.api.domain.ingest.service import list_drift, list_quarantine
    from arbora.api.ops.ingest import IngestQuarantineListParams

    def drift(drift_class: Any, **extra: Any) -> dict[str, Any]:
        return {
            "drift_id": f"d-{drift_class}",
            "source_id": "srv/stream",
            "class": drift_class,
            "state": "open",
            "opened_at_ms": 7,
            **extra,
        }

    classes = ["compatible", "widening", "narrowing", "rename", "breaking"]

    class Runner:
        def __init__(self, rows: list[Any]) -> None:
            self.rows = rows
            self.asked: list[Any] = []

        async def list_drift(self, *, tenant: str, source_id: str | None = None) -> Any:
            return {"drift": self.rows}

        async def get_drift(self, *, tenant: str, drift_id: str) -> Any:
            return self.rows[0]

        async def list_quarantine(self, *, tenant: str, cursor: Any, limit: int) -> Any:
            self.asked.append((tenant, cursor, limit))
            return {
                "items": [
                    {
                        "record_id": "r1",
                        "source_id": "srv/stream",
                        "reason_code": code,
                        "at_ms": 9,
                    }
                    for code in (
                        "DOCUMENT_NORMALIZATION_FAILED",
                        "ATOM_PROVENANCE_MISSING",
                        "MAPPING_REVISION_MISMATCH",
                    )
                ],
                "next_cursor": "n",
            }

    runner = Runner([drift(c) for c in classes])
    context = _context(runner=runner)
    listed = (await list_drift(context, {}, None))["value"]["drift"]
    assert [row["class"] for row in listed] == classes
    assert all(
        set(row) == {"drift_id", "source_id", "class", "state", "opened_at_ms"}
        for row in listed
    )
    got = (await get_drift(context, {"drift_id": "d-compatible"}, None))["value"]
    assert got == listed[0]
    # An unserved key is dropped, never passed on.
    (leaky,) = (
        await list_drift(
            _context(runner=Runner([drift("breaking", payload="secret")])), {}, None
        )
    )["value"]["drift"]
    assert "payload" not in leaky
    new_words = Runner([drift("split"), drift("rename", state="parked")])
    split, parked = (await list_drift(_context(runner=new_words), {}, None))["value"][
        "drift"
    ]
    assert (split["class"], split["state"]) == ("unknown", "open")
    assert split["unknown_words"] == {"class": "split"}
    assert (parked["class"], parked["state"]) == ("rename", "unknown")
    for bad in (drift(None), drift("rename", state=None)):
        with pytest.raises(OperationRefused) as refused:
            await list_drift(_context(runner=Runner([bad])), {}, None)
        assert refused.value.code == "UNAVAILABLE"

    quarantine = (await list_quarantine(context, {"limit": 3, "cursor": "c"}, None))[
        "value"
    ]
    assert runner.asked == [("tenant-a", "c", 3)]
    assert quarantine["next_cursor"] == "n"
    assert [r["reason_code"] for r in quarantine["items"]] == [
        "DOCUMENT_NORMALIZATION_FAILED",
        "ATOM_PROVENANCE_MISSING",
        "MAPPING_REVISION_MISMATCH",
    ]
    assert all(
        set(r) == {"record_id", "source_id", "reason_code", "at_ms"}
        for r in quarantine["items"]
    )
    assert IngestQuarantineListParams().limit == 50
    with pytest.raises(ValueError):
        IngestQuarantineListParams(limit=101)
    spec = {op.id: op for op in operations()}["ingest.quarantine.list"]
    assert spec.scopes == frozenset({"kg:read"}) and spec.effect.value == "read"

    # A payload is never passed on, neither as a field nor as the text of a new reason.
    class Leaky(Runner):
        async def list_quarantine(self, **_: Any) -> Any:
            return {
                "items": [
                    {
                        "record_id": "r",
                        "source_id": "s",
                        "reason_code": "text of the document",
                        "at_ms": 1,
                        "payload": "p",
                    }
                ]
            }

    (row,) = (await list_quarantine(_context(runner=Leaky([])), {}, None))["value"][
        "items"
    ]
    assert row == {
        "record_id": "r",
        "source_id": "s",
        "reason_code": "unknown",
        "at_ms": 1,
    }
    # No runner bound.
    with pytest.raises(OperationRefused) as none:
        await list_quarantine(_context(runner=None), {}, None)
    assert none.value.code == "UNAVAILABLE"
