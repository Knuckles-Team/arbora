"""Typed ingestion-runner facade for the Arbora operation registry.

ARBORA-OPS-R020.1/R020.2: Arbora exposes ingest operations for repository
indexing, source sync, pack and job management, drift listing and repair,
and embedding admission (ARBORA-OPS-R020.3 through R020.5 remain), but
calls the ingestion SDK only through one typed runner port. An uncomposed
runner fails closed with a typed ``UNAVAILABLE`` refusal rather than an
opaque error or a silent no-op, matching the ``arbora.access``/
``arbora.fleet`` service layer convention: pure functions over the
verified operation context, params, and op spec, reusable across every
surface the invoke pipeline serves.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry.offer import not_offered
from arbora.core.foreign_words import ForeignWords, Unknown

IngestSyncMode = Literal["full", "incremental"]
IngestJobStatus = Literal["queued", "running", "completed", "failed"]


class IngestSourceState(StrEnum):
    """Whether an ingestion source or pack is syncing, held, or failing."""

    ACTIVE = "active"
    PAUSED = "paused"
    ERROR = "error"


class IngestSyncReceipt(ForeignWords):
    """A durable record of one accepted source-sync request."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    foreign = ("status",)

    job_id: str
    source_id: str
    tenant: str
    mode: IngestSyncMode
    status: IngestJobStatus | Unknown
    #: Why a failed sync failed: the SDK reason code, never a payload
    #: (ARBORA-OPS-R020.6.8).
    reason: str | None = None
    #: The engine refusal code when ``reason`` is ``ingest_refused``.
    engine_code: str | None = None
    #: What the accepted pack lacks when ``reason`` is ``contract_not_accepted``.
    detail: str | None = None


class IngestIndexReceipt(BaseModel):
    """A durable record of one accepted repository-index request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str
    repo_id: str
    tenant: str
    status: IngestJobStatus


class IngestSourceRecord(BaseModel):
    """One ingestion source's identity and current state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: str
    tenant: str
    state: IngestSourceState
    connector: str | None = None
    record_type: str | None = None
    incremental: bool | None = None
    cursor: str | None = None
    records: int | None = None
    last_job_id: str | None = None
    sync_state: str | None = None
    sync_reason: str | None = None
    sync_engine_code: str | None = None
    #: How arbora's connection to the connector is now, as in ``fleet.status``; ``None``
    #: when there is none. ``state`` is about the last sync only.
    connector_state: str | None = None
    #: When the last sync ended, however it ended; ``None`` before the first one.
    synced_at_ms: int | None = None


class IngestSourceInventory(BaseModel):
    """A tenant's full ingestion-source inventory."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sources: tuple[IngestSourceRecord, ...]
    #: Connected servers that did not say which sources they have.
    unavailable: tuple[str, ...] = ()


class IngestPackRecord(BaseModel):
    """One ingestion pack's identity and current state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pack_id: str
    tenant: str
    state: IngestSourceState
    #: How arbora's connection to the connector is now, as in ``fleet.status``; ``None``
    #: when there is none. ``state`` is about the last sync only.
    connector_state: str | None = None


class IngestPackInventory(BaseModel):
    """A tenant's full ingestion-pack inventory."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    packs: tuple[IngestPackRecord, ...]
    #: Connected servers that did not say which sources they have.
    unavailable: tuple[str, ...] = ()


IngestJobKind = Literal[
    "ingest", "ingest_url", "ingest_knowledge_pack", "fact_extract", "distill", "sync"
]


class IngestJobRecord(ForeignWords):
    """One durable ingestion job's identity and current state."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    foreign = ("status",)

    job_id: str
    tenant: str
    status: IngestJobStatus | Unknown
    #: The source a sync ran for, or the target a submission names (ARBORA-OPS-R971).
    source_id: str | None = None
    kind: IngestJobKind
    created_at_ms: int | None = Field(default=None, ge=0)
    #: Null until the job is completed or failed.
    finished_at_ms: int | None = Field(default=None, ge=0)
    #: The failure cause the job recorded (ARBORA-OPS-R020.6.8).
    reason: str | None = None
    engine_code: str | None = None


IngestSubmissionKind = Literal[
    "ingest", "ingest_url", "ingest_knowledge_pack", "fact_extract", "distill"
]


class IngestSubmissionReceipt(BaseModel):
    """A durable record of one accepted ingest submission."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str
    tenant: str
    kind: IngestSubmissionKind
    status: IngestJobStatus


class IngestJobInventory(BaseModel):
    """One page of a tenant's durable ingestion jobs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    jobs: tuple[IngestJobRecord, ...]
    next_cursor: str | None = None


class IngestJobControlReceipt(BaseModel):
    """The outcome of one job control request (cancel, prioritize)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str
    tenant: str
    action: Literal["cancel", "prioritize"]
    applied: bool


@runtime_checkable
class IngestRunner(Protocol):
    """The one typed port Arbora calls the ingestion SDK through.

    ARBORA-OPS-R020.3 through R020.5 add further port methods (pack/job
    management, drift repair, embedding admission) as their own slices land;
    this port now covers the R020.1 source-sync entry point and the R020.2
    repository-indexing and source-inventory entry points.
    """

    async def sync_source(
        self,
        *,
        tenant: str,
        source_id: str,
        mode: str,
        idempotency_key: str,
        caller: Any = None,
    ) -> IngestSyncReceipt: ...

    async def index_repository(
        self,
        *,
        tenant: str,
        repo_id: str,
        idempotency_key: str,
        max_working_bytes: int | None = None,
    ) -> IngestIndexReceipt: ...

    async def list_sources(
        self, *, tenant: str, caller: Any = None
    ) -> IngestSourceInventory: ...

    async def get_source_status(
        self, *, tenant: str, source_id: str, caller: Any = None
    ) -> IngestSourceRecord: ...

    async def list_packs(
        self, *, tenant: str, caller: Any = None
    ) -> IngestPackInventory: ...

    async def get_job_status(self, *, tenant: str, job_id: str) -> IngestJobRecord: ...

    async def submit_ingest(
        self,
        *,
        tenant: str,
        kind: str,
        target: str,
        options: Mapping[str, str],
        idempotency_key: str,
        caller: Any = None,
    ) -> IngestSubmissionReceipt: ...

    async def list_jobs(
        self,
        *,
        tenant: str,
        cursor: str | None = None,
        limit: int = 50,
        caller: Any = None,
    ) -> IngestJobInventory: ...

    async def cancel_job(
        self, *, tenant: str, job_id: str, caller: Any = None
    ) -> IngestJobControlReceipt: ...

    async def prioritize_job(
        self, *, tenant: str, job_id: str, bucket: int, caller: Any = None
    ) -> IngestJobControlReceipt: ...
    # ARBORA-OPS-R020.4: drift listing and repair-with-approval.
    async def list_drift(
        self, *, tenant: str, source_id: str | None = None
    ) -> Mapping[str, Any]: ...

    async def get_drift(self, *, tenant: str, drift_id: str) -> Mapping[str, Any]: ...

    async def propose_repair(
        self, *, tenant: str, drift_id: str, idempotency_key: str
    ) -> Mapping[str, Any]: ...

    async def get_repair(
        self, *, tenant: str, repair_id: str
    ) -> Mapping[str, Any] | None: ...

    async def apply_repair(
        self, *, tenant: str, repair_id: str, approval_ref: str, idempotency_key: str
    ) -> Mapping[str, Any]: ...

    # ARBORA-OPS-R020.5: embedding admission and re-embedding.
    async def admit_embedding(
        self, *, tenant: str, model: str, dimensions: int, idempotency_key: str
    ) -> Mapping[str, Any]: ...

    async def reembed(
        self, *, tenant: str, source_id: str, model: str, idempotency_key: str
    ) -> Mapping[str, Any]: ...


def _bound_runner(context: Any) -> IngestRunner:
    runner = context.services.get("ingest_runner")
    if runner is None:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "ingest runner is not composed"}
        )
    return runner


async def sync_source(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Request a durable source sync through the composed ingestion runner."""
    if not context.idempotency_key:
        raise ValueError("Idempotency-Key is required")
    runner = _bound_runner(context)
    receipt = await runner.sync_source(
        tenant=context.caller.tenant,
        source_id=params["source_id"],
        mode=params["mode"],
        idempotency_key=context.idempotency_key,
        caller=context.caller,
    )
    return {"value": receipt.model_dump(mode="json", exclude_none=True)}


#: The engine knob that bounds one index job's working bytes (MEDULLA-OBSERVE-R006.12).
INDEX_KNOB = "scheduler.index_max_working_bytes"
_KNOB_PAGE = 500
_KNOB_PAGES = 8


async def engine_index_knob(context: Any) -> int | None:
    """Read the engine's index working-bytes knob from ``Introspect`` section ``knobs``.

    ``None`` when the engine lists no such knob, so the host grant alone bounds the tenant.
    The engine still refuses a job past its own knob.
    """
    from arbora.api.ops.engine_calls import engine_send

    cursor: str | None = None
    for _ in range(_KNOB_PAGES):
        params: dict[str, Any] = {"section": "knobs", "limit": _KNOB_PAGE}
        if cursor is not None:
            params["cursor"] = cursor
        page = await engine_send(context, "Introspect", params)
        for row in page.get("rows") or ():
            if row.get("key") == INDEX_KNOB:
                return int(row["value"])
        cursor = page.get("next_cursor")
        if not cursor:
            return None
    return None


async def resource_grant_bytes(context: Any) -> int:
    """The working bytes one tenant may hold at once: the host grant clamped to the engine knob.

    ARBORA-CAPACITY-R753: ``IndexRepository`` has no ``max_working_bytes`` request field;
    the engine knob ``scheduler.index_max_working_bytes`` bounds each job and is reserved
    per job. The knob is read through ``Introspect`` section ``knobs``
    (:func:`engine_index_knob`). With no knob listed the host grant alone bounds the tenant.
    """
    host = int(context.services["config"].resource_grants_max_working_bytes)
    knob = await engine_index_knob(context)
    return min(host, int(knob)) if knob else host


@not_offered("ARBORA-OPS-R020.2")
async def index_repository(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Request a durable repository index through the composed ingestion runner."""
    if not context.idempotency_key:
        raise ValueError("Idempotency-Key is required")
    runner = _bound_runner(context)
    repo_id = params["repo_id"]
    grant = params.get("max_working_bytes")
    if grant is None:
        receipt = await runner.index_repository(
            tenant=context.caller.tenant,
            repo_id=repo_id,
            idempotency_key=context.idempotency_key,
        )
        return {"value": receipt.model_dump(mode="json")}
    from arbora.api.ops.resource_grants import ResourceGrantLedger

    ledger = ResourceGrantLedger(context, limit=await resource_grant_bytes(context))
    job_key = f"{repo_id}:{context.idempotency_key}"
    try:
        await ledger.admit(job_key, int(grant))
        receipt = await runner.index_repository(
            tenant=context.caller.tenant,
            repo_id=repo_id,
            idempotency_key=context.idempotency_key,
            max_working_bytes=int(grant),
        )
    finally:
        # The grant is released on success, cancellation and failure alike,
        # including a failed admission: the engine accounts the running job.
        await ledger.release(job_key)
    return {"value": receipt.model_dump(mode="json")}


async def list_sources(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """List this tenant's ingestion sources through the composed runner."""
    runner = _bound_runner(context)
    inventory = await runner.list_sources(
        tenant=context.caller.tenant, caller=context.caller
    )
    return {"value": inventory.model_dump(mode="json", exclude_none=True)}


async def get_source_status(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Show one ingestion source's current status through the composed runner."""
    runner = _bound_runner(context)
    record = await runner.get_source_status(
        tenant=context.caller.tenant,
        source_id=params["source_id"],
        caller=context.caller,
    )
    return {"value": record.model_dump(mode="json", exclude_none=True)}


async def list_packs(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """List this tenant's ingestion packs through the composed runner."""
    runner = _bound_runner(context)
    inventory = await runner.list_packs(
        tenant=context.caller.tenant, caller=context.caller
    )
    return {"value": inventory.model_dump(mode="json")}


def _unknown_state(record: IngestJobRecord) -> dict[str, dict[str, str]]:
    """The engine's own word for a state that this version does not know."""
    word = record.unknown_words.get("status")
    return {"unknown_words": {"state": word}} if word else {}


def job_value(record: IngestJobRecord) -> dict[str, Any]:
    """The closed job record; times stay present as null, the source and cause only when set.

    The engine shows the source of a job to its submitter and to an administrator. For
    anybody else ``source_id`` is left out.
    """
    value: dict[str, Any] = {
        "job_id": record.job_id,
        "kind": record.kind,
        "state": record.status,
        "created_at_ms": record.created_at_ms,
        "finished_at_ms": record.finished_at_ms,
        **_unknown_state(record),
    }
    for known in ("source_id", "reason", "engine_code"):
        if getattr(record, known) is not None:
            value[known] = getattr(record, known)
    return value


def jobs_value(page: IngestJobInventory) -> dict[str, Any]:
    return {
        "jobs": [job_value(job) for job in page.jobs],
        "next_cursor": page.next_cursor,
    }


async def get_job_status(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Report one durable ingestion job's state through the composed runner."""
    runner = _bound_runner(context)
    record = await runner.get_job_status(
        tenant=context.caller.tenant, job_id=params["job_id"]
    )
    return {"value": job_value(record)}


@not_offered("ARBORA-OPS-R020.6.13")
async def submit_ingest(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Submit one ingest, URL, pack, fact-extract or distill job (ARBORA-HOST-R005.2.3.2)."""
    if not context.idempotency_key:
        raise ValueError("Idempotency-Key is required")
    runner = _bound_runner(context)
    receipt = await runner.submit_ingest(
        tenant=context.caller.tenant,
        kind=params["kind"],
        target=params["target"],
        options=dict(params.get("options") or {}),
        idempotency_key=context.idempotency_key,
        caller=context.caller,
    )
    return {"value": receipt.model_dump(mode="json")}


async def list_jobs(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """List this tenant's durable ingestion jobs (ARBORA-HOST-R005.2.3.4)."""
    runner = _bound_runner(context)
    page = await runner.list_jobs(
        tenant=context.caller.tenant,
        cursor=params.get("cursor"),
        limit=params.get("limit", 50),
        caller=context.caller,
    )
    return {"value": jobs_value(page)}


async def cancel_job(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Cancel one pending ingestion job (ARBORA-HOST-R005.2.3.4)."""
    runner = _bound_runner(context)
    receipt = await runner.cancel_job(
        tenant=context.caller.tenant, job_id=params["job_id"], caller=context.caller
    )
    return {"value": receipt.model_dump(mode="json")}


async def prioritize_job(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Re-prioritize one ingestion job (ARBORA-HOST-R005.2.3.4)."""
    runner = _bound_runner(context)
    receipt = await runner.prioritize_job(
        tenant=context.caller.tenant,
        job_id=params["job_id"],
        bucket=params["bucket"],
        caller=context.caller,
    )
    return {"value": receipt.model_dump(mode="json")}


def _require_key(context: Any) -> str:
    if not context.idempotency_key:
        raise ValueError("Idempotency-Key is required")
    return str(context.idempotency_key)


DriftClass = Literal["compatible", "widening", "narrowing", "rename", "breaking"]
QuarantineReason = Literal[
    "DOCUMENT_NORMALIZATION_FAILED",
    "ATOM_PROVENANCE_MISSING",
    "MAPPING_REVISION_MISMATCH",
]


class DriftRecord(ForeignWords):
    """One drift record as the engine classified it (ARBORA-OPS-R972)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    foreign = ("drift_class", "state")

    drift_id: str = Field(min_length=1, max_length=256)
    source_id: str = Field(min_length=1, max_length=256)
    drift_class: DriftClass | Unknown = Field(alias="class")
    state: Literal["open", "closed"] | Unknown
    opened_at_ms: int = Field(ge=0, strict=True)


class QuarantineRecord(ForeignWords):
    """One quarantined record: its reason code verbatim, never its payload."""

    model_config = ConfigDict(extra="forbid")

    foreign = ("reason_code",)

    record_id: str = Field(min_length=1, max_length=512)
    source_id: str = Field(min_length=1, max_length=256)
    reason_code: QuarantineReason | Unknown
    at_ms: int = Field(ge=0, strict=True)


def _shaped(
    model: type[BaseModel], row: Any, keys: Mapping[str, str]
) -> dict[str, Any]:
    """One engine row as a closed record; a missing or unknown field is ``UNAVAILABLE``."""
    from pydantic import ValidationError

    try:
        if not isinstance(row, Mapping):
            raise ValueError("a row is a mapping")
        fields = {name: row[src] for name, src in keys.items() if src in row}
        return model.model_validate(fields).model_dump(mode="json", by_alias=True)
    except (ValidationError, ValueError):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "unexpected engine answer"}
        ) from None


def _shaped_rows(
    model: type[BaseModel], rows: Any, keys: Mapping[str, str]
) -> list[dict[str, Any]]:
    if not isinstance(rows, (list, tuple)):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    return [_shaped(model, row, keys) for row in rows]


_DRIFT_KEYS = MappingProxyType(
    {
        "drift_id": "drift_id",
        "source_id": "source_id",
        "class": "class",
        "state": "state",
        "opened_at_ms": "opened_at_ms",
    }
)
_QUARANTINE_KEYS = MappingProxyType(
    {
        "record_id": "record_id",
        "source_id": "source_id",
        "reason_code": "reason_code",
        "at_ms": "at_ms",
    }
)


@not_offered("ARBORA-OPS-R020.4")
async def list_drift(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """List this tenant's detected source drift through the composed runner."""
    runner = _bound_runner(context)
    found = await runner.list_drift(
        tenant=context.caller.tenant, source_id=params.get("source_id")
    )
    rows = found.get("drift", found.get("items", []))
    return {"value": {"drift": _shaped_rows(DriftRecord, rows, _DRIFT_KEYS)}}


@not_offered("ARBORA-OPS-R020.4")
async def get_drift(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Show one drift record through the composed runner."""
    runner = _bound_runner(context)
    found = await runner.get_drift(
        tenant=context.caller.tenant, drift_id=params["drift_id"]
    )
    return {"value": _shaped(DriftRecord, found, _DRIFT_KEYS)}


@not_offered("ARBORA-OPS-R972")
async def list_quarantine(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """The tenant's quarantined records: reason codes only (ARBORA-OPS-R972)."""
    runner = _bound_runner(context)
    reader = getattr(runner, "list_quarantine", None)
    if reader is None:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "the runner serves no quarantine read"}
        )
    found = await reader(
        tenant=context.caller.tenant,
        cursor=params.get("cursor"),
        limit=params.get("limit", 50),
    )
    return {
        "value": {
            "items": _shaped_rows(
                QuarantineRecord, found.get("items", []), _QUARANTINE_KEYS
            ),
            "next_cursor": found.get("next_cursor"),
        }
    }


@not_offered("ARBORA-OPS-R020.4")
async def propose_repair(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Record a repair proposal with its preview; nothing is applied."""
    key = _require_key(context)
    runner = _bound_runner(context)
    proposal = await runner.propose_repair(
        tenant=context.caller.tenant,
        drift_id=params["drift_id"],
        idempotency_key=key,
    )
    return {"value": dict(proposal)}


@not_offered("ARBORA-OPS-R020.4")
async def approve_repair(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Apply a previewed repair, but only against an approval reference."""
    key = _require_key(context)
    runner = _bound_runner(context)
    proposal = await runner.get_repair(
        tenant=context.caller.tenant, repair_id=params["repair_id"]
    )
    if proposal is None:
        raise LookupError("repair proposal not found")
    if not proposal.get("preview"):
        raise OperationRefused(
            "PRECONDITION_FAILED", {"reason": "repair has no recorded preview"}
        )
    applied = await runner.apply_repair(
        tenant=context.caller.tenant,
        repair_id=params["repair_id"],
        approval_ref=params["approval_ref"],
        idempotency_key=key,
    )
    return {"value": dict(applied)}


@not_offered("ARBORA-OPS-R020.5")
async def admit_embedding(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Admit an embedding model/dimension through the composed runner."""
    key = _require_key(context)
    runner = _bound_runner(context)
    receipt = await runner.admit_embedding(
        tenant=context.caller.tenant,
        model=params["model"],
        dimensions=params["dimensions"],
        idempotency_key=key,
    )
    return {"value": dict(receipt)}


@not_offered("ARBORA-OPS-R020.5")
async def reembed(context: Any, params: Mapping[str, Any], op: Any) -> Any:
    """Request a durable re-embedding job through the composed runner."""
    key = _require_key(context)
    runner = _bound_runner(context)
    receipt = await runner.reembed(
        tenant=context.caller.tenant,
        source_id=params["source_id"],
        model=params["model"],
        idempotency_key=key,
    )
    return {"value": dict(receipt)}
