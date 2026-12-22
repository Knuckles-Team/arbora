"""Whether the engine's accepted pack allows a source sync (ARBORA-OPS-R020.6.2)."""

from __future__ import annotations

import logging
from typing import Any

from medulla import EngineResponseError
from scion_sdk.ingest.errors import ContractNotAcceptedError
from scion_sdk.ingest.source_sync import (
    ContractSource,
    SourceSyncError,
    SourceSyncReport,
    transition_checkpoint,
)

__all__ = [
    "CONTRACT_NOT_ACCEPTED",
    "ContractWatch",
    "accepted_contract_source",
    "note_refused_sync",
    "refusal_detail",
    "show_refused_sync",
]

logger = logging.getLogger(__name__)

#: The longest detail that a log line and an answer carry.
DETAIL_CHARS = 300

#: The SDK's own code for a connector whose pack the engine has not accepted.
CONTRACT_NOT_ACCEPTED = ContractNotAcceptedError.code


def _without_code(message: str) -> str:
    """One bounded line: the names in it can come from the source."""
    line = " ".join(message.removeprefix(f"{CONTRACT_NOT_ACCEPTED}: ").split())
    return line[:DETAIL_CHARS]


def refusal_detail(error: SourceSyncError) -> str | None:
    """What the accepted pack lacks, when that is why a sync was refused."""
    if error.reason != CONTRACT_NOT_ACCEPTED:
        return None
    return _without_code(str(error))


class ContractWatch:
    """Remember why the engine's accepted pack does not allow a batch of this run."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.refusal: str | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def submit(self, binding: Any, changes: Any) -> Any:
        try:
            return await self._inner.submit(binding, changes)
        except ContractNotAcceptedError as refused:
            # The SDK names the connector, version, type and field, never a value.
            self.refusal = _without_code(str(refused))
            raise

    def reason_of(self, report: SourceSyncReport) -> tuple[str | None, str | None]:
        """The reason of a finished run and its detail.

        The SDK calls every refused batch ``ingest_refused``; this one has a name.
        """
        if report.state == "failed" and self.refusal:
            return CONTRACT_NOT_ACCEPTED, self.refusal
        return report.reason, None


async def note_refused_sync(
    checkpoints: Any,
    connector: str,
    source_id: str,
    job_id: str,
    reason: str,
) -> None:
    """Show a sync refused before its run in the source status; the cursor stays."""
    state, version = await checkpoints.load(connector, source_id)
    refused = transition_checkpoint(
        state, "sync_failed", last_job_id=job_id, last_report={"reason": reason}
    )
    await checkpoints.store(refused, version)


async def show_refused_sync(checkpoints: Any, connector: str, *refused: str) -> None:
    """``note_refused_sync``, whose own failure never hides the refusal."""
    try:
        await note_refused_sync(checkpoints, connector, *refused)
    except Exception:  # the refusal itself is the answer, and ends the job
        logger.warning(
            "source status of %s does not show the refusal", refused[0], exc_info=True
        )


async def _pack_status(client: Any, tenant: str, connector: str) -> Any:
    from medulla.connector_pack import ConnectorPackClient

    try:
        return await ConnectorPackClient(client).status(
            tenant_id=tenant, connector=connector
        )
    except EngineResponseError as damaged:
        if damaged.code != "PACK_RECORD_UNDECODABLE":
            raise
        raise SourceSyncError(
            CONTRACT_NOT_ACCEPTED,
            f"the stored pack of {connector} is not readable, onboard it again",
        ) from damaged


async def accepted_contract_source(
    client: Any, tenant: str, connector: str
) -> ContractSource:
    """The contract the engine accepted for ``connector``: its pack head.

    The engine judges every batch against that pack; the revision is named in the
    evidence of the run. A connector with no accepted pack is refused here, before
    anything is read from its source (ARBORA-OPS-R020.6.2).
    """
    head = (await _pack_status(client, tenant, connector)).head
    if head is None:
        raise SourceSyncError(
            CONTRACT_NOT_ACCEPTED, f"the engine has no accepted pack of {connector}"
        )
    return ContractSource(revision=str(head.binding_revision))
