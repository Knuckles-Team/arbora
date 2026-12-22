"""Whether the engine's accepted pack allows a source sync (ARBORA-OPS-R020.6.2)."""

from __future__ import annotations

from typing import Any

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
]

#: The SDK's own code for a connector whose pack the engine has not accepted.
CONTRACT_NOT_ACCEPTED = ContractNotAcceptedError.code


def _without_code(message: str) -> str:
    return message.removeprefix(f"{CONTRACT_NOT_ACCEPTED}: ")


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


async def accepted_contract_source(
    client: Any, tenant: str, connector: str
) -> ContractSource:
    """The contract the engine accepted for ``connector``: its pack head.

    The engine judges every batch against that pack; the revision is named in the
    evidence of the run. A connector with no accepted pack is refused here, before
    anything is read from its source (ARBORA-OPS-R020.6.2).
    """
    from medulla.connector_pack import ConnectorPackClient

    status = await ConnectorPackClient(client).status(
        tenant_id=tenant, connector=connector
    )
    head = status.head
    if head is None:
        raise SourceSyncError(
            CONTRACT_NOT_ACCEPTED, f"the engine has no accepted pack of {connector}"
        )
    return ContractSource(revision=str(head.binding_revision))
