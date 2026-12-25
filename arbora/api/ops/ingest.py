"""Ingest operations for the Arbora intent registry (ARBORA-OPS-R020.1, R020.2).

ARBORA-OPS-R020 exposes ingest operations for repository indexing, source
sync, pack and job management, drift listing and repair, and embedding
admission, calling the ingestion SDK only through a typed runner facade
(:mod:`arbora.api.domain.ingest.service`). R020.1 proved the port's first entry point,
``ingest.sources.sync``: a durable job receipt on success and a typed
``UNAVAILABLE`` refusal when no runner is composed. This slice (R020.2) adds
``ingest.repositories.index`` and ``ingest.sources.{list,status}`` through
the same port. The remaining operation family (``ingest.packs.*``,
``ingest.jobs.*``, ``ingest.drift.*``, ``ingest.embedding.*``) is tracked as
ARBORA-OPS-R020.3 through R020.5 in ``specs/hosted-api-operations/``.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.domain.ingest.maintenance import run_maintenance
from arbora.api.domain.ingest.service import (
    admit_embedding,
    approve_repair,
    cancel_job,
    get_drift,
    get_job_status,
    get_source_status,
    index_repository,
    list_drift,
    list_jobs,
    list_packs,
    list_quarantine,
    list_sources,
    prioritize_job,
    propose_repair,
    reembed,
    submit_ingest,
    sync_source,
)
from arbora.api.registry import (
    AuditClass,
    Composite,
    Effect,
    Idempotency,
    OpSpec,
    Verb,
)
from arbora.core.foreign_words import ForeignWords, Unknown

#: Re-exported so ``registry_factory.get_registry()`` can resolve each
#: ``Composite(handler="arbora.api.ops.ingest.<name>")`` binding from this
#: module's own namespace, matching the ``access`` ops-module convention even
#: though the implementation lives in the service layer
#: (``arbora.api.domain.ingest.service``).
__all__ = [
    "NATIVE_IDEMPOTENCY",
    "admit_embedding",
    "approve_repair",
    "get_drift",
    "list_drift",
    "list_quarantine",
    "propose_repair",
    "reembed",
    "run_maintenance",
    "operations",
    "cancel_job",
    "get_job_status",
    "get_source_status",
    "index_repository",
    "list_jobs",
    "list_packs",
    "list_sources",
    "prioritize_job",
    "submit_ingest",
    "sync_source",
]


#: Operations whose idempotency the engine WorkItem authority owns
#: (ARBORA-OPS-R020.6.2): the sync's WorkItem is keyed by the caller's
#: idempotency key, so a replay returns the same durable job.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "ingest.sources.sync": "arbora.ingest.connector_sources:ConnectorIngestRunner",
        # The runner keys each drift repair, admission and re-embed by the caller's key
        # (ARBORA-OPS-R020.4, R020.5), so a replay returns the same durable record.
        "ingest.drift.repair_propose": "arbora.ingest.connector_sources:ConnectorIngestRunner",
        "ingest.drift.repair_approve": "arbora.ingest.connector_sources:ConnectorIngestRunner",
        "ingest.embedding.admit": "arbora.ingest.connector_sources:ConnectorIngestRunner",
        "ingest.embedding.reembed": "arbora.ingest.connector_sources:ConnectorIngestRunner",
        # Each admitted action is its own engine write under the caller's key (R886).
        "ingest.maintenance.run": "medulla:ingest-maintenance-actions",
    }
)


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IngestSourceSyncParams(_Params):
    source_id: str = Field(min_length=1, max_length=256)
    mode: str = Field(default="incremental", pattern=r"^(full|incremental)$")


class IngestSyncResult(_Params):
    #: Text fields; only ``unknown_words`` is a mapping (ARBORA-OPS-R905).
    value: dict[str, str | dict[str, str]]


class IngestRepositoryIndexParams(_Params):
    repo_id: str = Field(min_length=1, max_length=256)
    #: The job's working-byte grant, held in the engine ledger until the job ends.
    max_working_bytes: int | None = Field(default=None, ge=1)


class IngestIndexResult(_Params):
    value: dict[str, str]


class IngestSourcesListParams(_Params):
    pass


class IngestSourceListResult(_Params):
    value: dict[str, object]


class IngestSourceStatusParams(_Params):
    source_id: str = Field(min_length=1, max_length=256)


class IngestSourceStatusResult(_Params):
    value: dict[str, object]


class IngestPacksListParams(_Params):
    pass


class IngestPackListResult(_Params):
    value: dict[str, object]


class IngestJobStatusParams(_Params):
    job_id: str = Field(min_length=1, max_length=256)


class IngestJobRecordValue(_Params, ForeignWords):
    """One job as ``ingest.jobs.status`` and ``ingest.jobs.list`` serve it (ARBORA-OPS-R971)."""

    job_id: str = Field(min_length=1)
    #: Left out when the reader is neither the submitter nor an administrator.
    source_id: str | None = None
    kind: Literal[
        "ingest",
        "ingest_url",
        "ingest_knowledge_pack",
        "fact_extract",
        "distill",
        "sync",
    ]
    state: Literal["queued", "running", "completed", "failed"] | Unknown
    created_at_ms: int | None = Field(default=None, ge=0)
    #: Null until ``state`` is ``completed`` or ``failed``.
    finished_at_ms: int | None = Field(default=None, ge=0)
    #: The failure cause of a failed job (ARBORA-OPS-R020.6.8); absent otherwise.
    reason: str | None = None
    engine_code: str | None = None


class IngestJobStatusResult(_Params):
    value: IngestJobRecordValue


class IngestSubmitParams(_Params):
    kind: Literal[
        "ingest", "ingest_url", "ingest_knowledge_pack", "fact_extract", "distill"
    ]
    target: str = Field(min_length=1, max_length=2048)
    options: dict[str, str] = Field(default_factory=dict, max_length=8)


class IngestSubmitResult(_Params):
    value: dict[str, str]


class IngestJobsListParams(_Params):
    cursor: str | None = Field(default=None, max_length=512)
    limit: int = Field(default=50, ge=1, le=100)


class IngestJobsPage(_Params):
    jobs: list[IngestJobRecordValue]
    next_cursor: str | None = None


class IngestJobsListResult(_Params):
    value: IngestJobsPage


class IngestJobCancelParams(_Params):
    job_id: str = Field(min_length=1, max_length=256)


class IngestJobPrioritizeParams(_Params):
    job_id: str = Field(min_length=1, max_length=256)
    bucket: int = Field(ge=0, le=9)


class IngestJobControlResult(_Params):
    value: dict[str, object]


class IngestDriftListParams(_Params):
    source_id: str | None = Field(default=None, min_length=1, max_length=256)


class IngestDriftRefParams(_Params):
    drift_id: str = Field(min_length=1, max_length=256)


class IngestQuarantineListParams(_Params):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)


class IngestRepairApproveParams(_Params):
    repair_id: str = Field(min_length=1, max_length=256)
    approval_ref: str = Field(min_length=1, max_length=256)


class IngestEmbeddingAdmitParams(_Params):
    model: str = Field(min_length=1, max_length=256)
    dimensions: int = Field(ge=1, le=65536)


class IngestReembedParams(_Params):
    source_id: str = Field(min_length=1, max_length=256)
    model: str = Field(min_length=1, max_length=256)


class IngestMaintenanceParams(_Params):
    corpus: str = Field(min_length=1, max_length=256)
    window_end_ms: int = Field(ge=0)
    #: The owner's authorization; absent, the run refuses before any engine call.
    owner_authorization: str | None = Field(default=None, max_length=256)
    expected_revision: int = Field(ge=0)
    cost_ceiling: int = Field(ge=0)


class IngestValueResult(_Params):
    value: dict[str, object]


def _ingest_op(
    op_id: str,
    summary: str,
    example: str,
    params: type[_Params],
    handler: str,
    *,
    write: bool,
    verb: Verb,
) -> OpSpec:
    return OpSpec(
        id=op_id,
        verb=verb,
        summary=summary,
        examples=(example,),
        params=params,
        result=IngestValueResult,
        binding=Composite(handler=f"arbora.api.ops.ingest.{handler}"),
        scopes=frozenset({"ingest:write" if write else "ingest:read"}),
        effect=Effect.WRITE if write else Effect.READ,
        idempotency=Idempotency.KEY_REQUIRED if write else Idempotency.NATURAL,
        audit=AuditClass.EVENT if write else AuditClass.NONE,
    )


def _drift_embedding_operations() -> tuple[OpSpec, ...]:
    return (
        OpSpec(
            id="ingest.quarantine.list",
            verb=Verb.FIND,
            summary="List the records the ingest quarantined, by reason code",
            examples=("list quarantined ingest records",),
            params=IngestQuarantineListParams,
            result=IngestValueResult,
            binding=Composite(handler="arbora.api.ops.ingest.list_quarantine"),
            scopes=frozenset({"kg:read"}),
            effect=Effect.READ,
        ),
        _ingest_op(
            "ingest.drift.list",
            "List detected source drift",
            "list source drift",
            IngestDriftListParams,
            "list_drift",
            write=False,
            verb=Verb.FIND,
        ),
        _ingest_op(
            "ingest.drift.get",
            "Show one drift record",
            "show this drift",
            IngestDriftRefParams,
            "get_drift",
            write=False,
            verb=Verb.ASK,
        ),
        _ingest_op(
            "ingest.drift.repair_propose",
            "Propose a drift repair and record its preview without applying it",
            "propose a repair for this drift",
            IngestDriftRefParams,
            "propose_repair",
            write=True,
            verb=Verb.ACT,
        ),
        _ingest_op(
            "ingest.drift.repair_approve",
            "Apply a previewed drift repair against an approval reference",
            "approve this drift repair",
            IngestRepairApproveParams,
            "approve_repair",
            write=True,
            verb=Verb.ACT,
        ),
        _ingest_op(
            "ingest.embedding.admit",
            "Admit an embedding model for this tenant",
            "admit this embedding model",
            IngestEmbeddingAdmitParams,
            "admit_embedding",
            write=True,
            verb=Verb.ACT,
        ),
        _ingest_op(
            "ingest.embedding.reembed",
            "Request a durable re-embedding of one source",
            "re-embed this source",
            IngestReembedParams,
            "reembed",
            write=True,
            verb=Verb.ACT,
        ),
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        OpSpec(
            id="ingest.sources.sync",
            verb=Verb.ACT,
            summary="Request a durable sync of one ingestion source",
            examples=("sync this source now",),
            params=IngestSourceSyncParams,
            result=IngestSyncResult,
            binding=Composite(handler="arbora.api.ops.ingest.sync_source"),
            # The job is a work item that the caller submits.
            scopes=frozenset({"ingest:write", "work:submit"}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="ingest.repositories.index",
            verb=Verb.ACT,
            summary="Request a durable index of one repository",
            examples=("index this repository now",),
            params=IngestRepositoryIndexParams,
            result=IngestIndexResult,
            binding=Composite(handler="arbora.api.ops.ingest.index_repository"),
            scopes=frozenset({"ingest:write"}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="ingest.sources.list",
            verb=Verb.FIND,
            summary="List this tenant's ingestion sources",
            examples=("list my ingestion sources",),
            params=IngestSourcesListParams,
            result=IngestSourceListResult,
            binding=Composite(handler="arbora.api.ops.ingest.list_sources"),
            scopes=frozenset({"ingest:read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="ingest.sources.status",
            verb=Verb.ASK,
            summary="Show one ingestion source's current status",
            examples=("show the status of this ingestion source",),
            params=IngestSourceStatusParams,
            result=IngestSourceStatusResult,
            binding=Composite(handler="arbora.api.ops.ingest.get_source_status"),
            scopes=frozenset({"ingest:read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="ingest.packs.list",
            verb=Verb.FIND,
            summary="List this tenant's ingestion packs",
            examples=("list my ingestion packs",),
            params=IngestPacksListParams,
            result=IngestPackListResult,
            binding=Composite(handler="arbora.api.ops.ingest.list_packs"),
            scopes=frozenset({"ingest:read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="ingest.jobs.status",
            verb=Verb.ASK,
            summary="Show one durable ingestion job's current status",
            examples=("show the status of this ingestion job",),
            params=IngestJobStatusParams,
            result=IngestJobStatusResult,
            binding=Composite(handler="arbora.api.ops.ingest.get_job_status"),
            scopes=frozenset({"ingest:read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="ingest.submissions.create",
            verb=Verb.ACT,
            summary="Queue a durable ingest, URL, pack, fact-extract or distill job",
            examples=("ingest this url", "distill this document"),
            params=IngestSubmitParams,
            result=IngestSubmitResult,
            binding=Composite(handler="arbora.api.ops.ingest.submit_ingest"),
            scopes=frozenset({"ingest:write"}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="ingest.jobs.list",
            verb=Verb.FIND,
            summary="List this tenant's durable ingestion jobs",
            examples=("list my ingestion jobs",),
            params=IngestJobsListParams,
            result=IngestJobsListResult,
            binding=Composite(handler="arbora.api.ops.ingest.list_jobs"),
            scopes=frozenset({"ingest:read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="ingest.jobs.cancel",
            verb=Verb.ACT,
            summary="Cancel one pending ingestion job",
            examples=("cancel this ingestion job",),
            params=IngestJobCancelParams,
            result=IngestJobControlResult,
            binding=Composite(handler="arbora.api.ops.ingest.cancel_job"),
            scopes=frozenset({"ingest:write"}),
            effect=Effect.WRITE,
            idempotency=Idempotency.NATURAL,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="ingest.jobs.prioritize",
            verb=Verb.ACT,
            summary="Set the priority bucket of one ingestion job",
            examples=("prioritize this ingestion job",),
            params=IngestJobPrioritizeParams,
            result=IngestJobControlResult,
            binding=Composite(handler="arbora.api.ops.ingest.prioritize_job"),
            scopes=frozenset({"ingest:write"}),
            effect=Effect.WRITE,
            idempotency=Idempotency.NATURAL,
            audit=AuditClass.EVENT,
        ),
        *_drift_embedding_operations(),
        _ingest_op(
            "ingest.maintenance.run",
            "Measure ingest throughput and apply the engine-admitted maintenance actions",
            "repair the ingest shortfall",
            IngestMaintenanceParams,
            "run_maintenance",
            write=True,
            verb=Verb.ACT,
        ),
    )
