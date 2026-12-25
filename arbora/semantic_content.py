"""Independent semantic-pack provider composition."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

from scion_sdk.artifacts.content_pack import read_content_pack
from scion_sdk.mcp.content import ConnectorContent
from scion_sdk.ports.sink import CapturedConnectorPack, Sink
from scion_sdk.runner.provisioning import (
    ProvisionOutcome,
    provision_connector_content,
)

from arbora.content import content_providers

logger = logging.getLogger(__name__)

ContentProvider = Callable[[], ConnectorContent]
type AttachPack[T] = Callable[[str], Awaitable[T]]
type ReprojectPack[T] = Callable[[str], Awaitable[T]]


#: How long to wait at most before each repetition of an import.
REPEAT_PAUSES_S = (0.2, 0.5)
#: The head of a pack that nobody has read yet.
UNREAD: Any = object()


class PackHeadMoved(RuntimeError):
    """The engine holds another pack than the one that this import was judged against."""

    code = "PACK_HEAD_CONFLICT"


def head_key(head: Any) -> tuple[int, str] | None:
    """What identifies the head of a pack; ``None`` when the engine holds none."""
    if head is None:
        return None
    named = head if isinstance(head, Mapping) else vars(head)
    return int(named["binding_revision"]), str(named["pack_digest"])


@dataclass(slots=True)
class ImportTerms:
    """What one import was judged against, and how often it may still be repeated.

    The repetitions are counted in one place for all layers (ARBORA-FLEET-R041.17.9).
    """

    #: The head that was read before the judgement (:func:`head_key`).
    head: Any = UNREAD
    pauses: list[float] = field(default_factory=lambda: list(REPEAT_PAUSES_S))

    @classmethod
    def or_new(cls, terms: ImportTerms | None) -> ImportTerms:
        return terms if terms is not None else cls()

    def next_pause(self) -> float | None:
        """How long to wait before the next try; ``None`` when there is none."""
        if not self.pauses:
            return None
        longest = self.pauses.pop(0)
        return random.uniform(longest / 2, longest)  # nosec B311 - no secret

    def close(self) -> None:
        """No further try in this pass."""
        self.pauses.clear()

    def require_head(self, request: Mapping[str, Any]) -> None:
        """Refuse a request that would replace another head than the judged one."""
        named = request.get("expected_head")  # the wire leaves out an absent one
        if self.head is not UNREAD and head_key(named) != self.head:
            raise PackHeadMoved("the engine holds another pack than the one judged")


class SemanticContentNotReadyError(RuntimeError):
    """A required ConnectorPack head is absent, stale, or unattached."""


@dataclass(frozen=True, slots=True)
class SemanticProvisionReceipt[ReprojectReceiptT, AttachReceiptT]:
    """Unmodified receipts from the three owning authorities."""

    connector: str
    import_outcome: ProvisionOutcome
    reproject_receipt: ReprojectReceiptT
    attach_receipt: AttachReceiptT


def default_content_providers() -> tuple[ContentProvider, ...]:
    """Return the independently owned providers in this deployment."""

    return content_providers()


async def read_own_pack(content: ConnectorContent) -> CapturedConnectorPack:
    """The finished pack that the package of ``content`` brings; none is built here.

    Raises:
        DeliveredPackError: the pack is missing or does not fit; the text names the
            package and the command that builds it in a source checkout.
    """
    return await asyncio.to_thread(read_content_pack, content)


def required_content_connectors() -> tuple[str, ...]:
    """Return the independently declared connector identities required at startup."""

    connectors = tuple(provider().connector for provider in default_content_providers())
    if len(set(connectors)) != len(connectors):
        raise SemanticContentNotReadyError(
            "semantic content providers do not have unique connector identities"
        )
    return connectors


#: The engine's code for a stored pack row that an older engine wrote.
_UNDECODABLE = "PACK_RECORD_UNDECODABLE"


async def read_pack_status(client: Any, request: Any, graph: str) -> Any:
    """One connector's pack status; a record this engine cannot decode is no head.

    An engine upgrade can change the stored form of a pack. The engine then refuses the
    read and asks for a new import, which replaces the old rows. So the caller must see
    "never imported" and import, not a failure (ARBORA-FLEET-R041.16.1).
    """
    from medulla.generated.storage import send_connector_pack_status

    try:
        return await send_connector_pack_status(client, request, graph)
    except RuntimeError as exc:
        if getattr(exc, "code", None) != _UNDECODABLE:
            raise
        logger.warning(
            "%s: the stored pack is of an older form and is imported again",
            request.connector,
        )
        return SimpleNamespace(head=None, projection=None)


def _semantic_readers(
    status_reader: Callable[..., Awaitable[Any]] | None,
    schema_reader: Callable[..., Awaitable[Any]] | None,
) -> tuple[Callable[..., Awaitable[Any]], Callable[..., Awaitable[Any]]]:
    if schema_reader is None:
        from medulla.generated import reasoning

        schema_reader = cast(Any, reasoning).send_graph_schema_list
    if status_reader is None:
        status_reader = read_pack_status
    return status_reader, schema_reader


def _validated_connectors(connectors: Sequence[str]) -> tuple[str, ...]:
    expected = tuple(connectors)
    if not expected or len(set(expected)) != len(expected):
        raise SemanticContentNotReadyError(
            "required semantic connector identities are empty or duplicated"
        )
    return expected


async def _verify_semantic_connector(
    *,
    client: Any,
    tenant_id: str,
    graph: str,
    connector: str,
    attached: dict[str, Any],
    status_reader: Callable[..., Awaitable[Any]],
) -> None:
    from medulla.generated.connector_pack import ConnectorPackStatusRequest

    status = await status_reader(
        client,
        ConnectorPackStatusRequest(connector=connector, tenant_id=tenant_id),
        graph,
    )
    if status.head is None:
        raise SemanticContentNotReadyError(
            f"required semantic pack {connector!r} has no committed head"
        )
    # EG owns the projection target (its per-connector pack projection graph);
    # Arbora requires that projection to be applied and the pack's schema to
    # be attached to the serving graph below.
    projection = status.projection
    if getattr(projection, "projection", None) != "applied" or not getattr(
        projection, "graph", None
    ):
        raise SemanticContentNotReadyError(
            f"required semantic pack {connector!r} is not projected"
        )
    source = attached.get(f"pack:{connector}")
    origin = None if source is None else source.origin
    if (
        source is None
        or getattr(origin, "origin", None) != "pack"
        or getattr(origin, "connector", None) != connector
        or getattr(origin, "record_id", None) != status.head.record_id
        or not source.shapes_sha256
    ):
        raise SemanticContentNotReadyError(
            f"required semantic pack {connector!r} is absent or stale"
        )


async def verify_semantic_content(
    *,
    client: Any,
    tenant_id: str,
    graph: str,
    connectors: Sequence[str],
    status_reader: Callable[..., Awaitable[Any]] | None = None,
    schema_reader: Callable[..., Awaitable[Any]] | None = None,
) -> None:
    """Prove current pack heads are projected and attached to ``graph``.

    This is the serving-plane operation: it performs only generated EG reads.
    Provisioning and ``AttachPack`` remain an explicit deployment operation.
    """

    status_reader, schema_reader = _semantic_readers(status_reader, schema_reader)
    expected = _validated_connectors(connectors)
    view = await schema_reader(client, {}, graph)
    attached = {
        source.source_id: source
        for source in view.dynamic_sources
        if source.source_id.startswith("pack:")
    }
    for connector in expected:
        await _verify_semantic_connector(
            client=client,
            tenant_id=tenant_id,
            graph=graph,
            connector=connector,
            attached=attached,
            status_reader=status_reader,
        )


async def provision_semantic_content[ReprojectReceiptT, AttachReceiptT](
    providers: Sequence[ContentProvider],
    *,
    sink: Sink,
    reproject_pack: ReprojectPack[ReprojectReceiptT],
    attach_pack: AttachPack[AttachReceiptT],
) -> tuple[SemanticProvisionReceipt[ReprojectReceiptT, AttachReceiptT], ...]:
    """Import and attach each provider under its own connector identity.

    ``sink`` is the already-authenticated SDK Medulla sink and
    ``attach_pack`` is the GraphSchema application port. This function owns no
    credentials, mutation context, pack DTO, or SHACL interpretation.
    """

    contents = tuple(provider() for provider in providers)
    connectors = tuple(content.connector for content in contents)
    if len(set(connectors)) != len(connectors):
        raise ValueError("semantic content providers must have unique connectors")
    receipts: list[SemanticProvisionReceipt[ReprojectReceiptT, AttachReceiptT]] = []
    for content in contents:
        outcome = await provision_connector_content(content, sink=sink)
        reproject_receipt = await reproject_pack(content.connector)
        attach_receipt = await attach_pack(content.connector)
        receipts.append(
            SemanticProvisionReceipt(
                connector=content.connector,
                import_outcome=outcome,
                reproject_receipt=reproject_receipt,
                attach_receipt=attach_receipt,
            )
        )
    return tuple(receipts)


__all__ = [
    "AttachPack",
    "ContentProvider",
    "ReprojectPack",
    "SemanticProvisionReceipt",
    "SemanticContentNotReadyError",
    "default_content_providers",
    "provision_semantic_content",
    "read_own_pack",
    "required_content_connectors",
    "verify_semantic_content",
]
