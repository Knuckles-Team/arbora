"""Finance delivery receipts read (ARBORA-DATA-MARKET-R009.4).

``finance.receipts.list`` shows a person their own receipts. An administrator can ask
for those of everybody, by their own request only, and that read has an audit entry.
The engine owns the receipt and its delivery machine; Arbora keeps no receipt store
and writes nothing. The engine shows what the process wrote to the process only, so the
process reads the receipts and this module leaves out what is not the caller's. A
receipt id is a hash of the tenant, kind and idempotency key, so one receipt is one
item and a channel retry raises ``attempt`` without adding an item.
"""

from __future__ import annotations

from collections.abc import Mapping
from operator import itemgetter
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from arbora.api.domain.finance import read_models
from arbora.api.domain.finance.fleet_read_port import ReadRequest
from arbora.api.invoke.audit import recorded_effect
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.engine_calls import (
    PROCESS_READ_SCOPE,
    engine_send_as_process,
    node_rows,
    unavailable,
)
from arbora.api.ops.finance import _authority  # noqa: PLC2701
from arbora.api.registry import OpSpec
from arbora.core.agent_names import EVERY_RUN_SCOPE
from arbora.core.all_pages import after_last_row, all_pages
from arbora.core.foreign_words import UNKNOWN, ForeignWords, Unknown
from arbora.run_origin import controls_every_run

ReceiptKind = Literal["alert_delivery", "schedule_run", "dca_proposal"]
ReceiptState = Literal["due", "claimed", "delivered", "completed", "missed", "failed"]


#: How many receipts one read of the engine brings.
_PAGE = 500


class ReceiptsListParams(Params):
    kind: ReceiptKind | None = None
    state: ReceiptState | None = None
    limit: int = Field(default=50, ge=1, le=200)
    everybody: bool = Field(
        default=False,
        description="Receipts of all people of the tenant; for an administrator.",
    )


class ReceiptItem(Params, ForeignWords):
    receipt_id: str
    event_id: str
    kind: str
    state: ReceiptState | Unknown
    mode: str
    occurred_at: str
    channel: str
    attempt: int = Field(ge=1)


class ReceiptsListResult(Params):
    items: list[ReceiptItem]


def _item(receipt_id: str, stored: Mapping[str, Any]) -> dict[str, Any]:
    try:
        return {
            "receipt_id": receipt_id,
            "event_id": stored["receiptEventId"],
            "kind": stored["receiptKind"],
            "state": stored["receiptState"],
            "mode": stored["receiptMode"],
            "occurred_at": stored["recordedAt"],
            "channel": stored["receiptChannel"],
            "attempt": stored["receiptAttempt"],
        }
    except KeyError:
        raise unavailable("engine result malformed") from None


async def _stored(context: Any) -> list[tuple[str, dict[str, Any]]]:
    """Every receipt of the caller's tenant, read to the end by the process."""

    async def read(after: str | None) -> list[tuple[str, dict[str, Any]]]:
        request = {"label": "FinanceReceipt", "limit": _PAGE, "after": after}
        answer = await engine_send_as_process(
            context, "GetNodesByLabel", request, scope=PROCESS_READ_SCOPE
        )
        return node_rows(answer)

    tenant = str(context.caller.tenant)
    pages = all_pages(read, after_last_row(_PAGE, itemgetter(0)))
    rows = [row async for page in pages for row in page]
    return [(node, held) for node, held in rows if held.get("tenantKey") == tenant]


def _owner_of(stored: Mapping[str, Any]) -> Any:
    """Whose receipt this is.

    The engine names the person who wrote a row, so a person's receipt is always their
    own. A row of the process has no such name, and there its own word counts.
    """
    return stored.get("_owner_id", stored.get("owner"))


def _wanted(params: Mapping[str, Any], stored: Mapping[str, Any]) -> bool:
    asked = (("kind", "receiptKind"), ("state", "receiptState"))
    return all(params.get(key) in (None, stored.get(held)) for key, held in asked)


def _listed(
    params: Mapping[str, Any], rows: list[tuple[str, dict[str, Any]]]
) -> dict[str, Any]:
    items = [_item(node, held) for node, held in rows if _wanted(params, held)]
    items.sort(key=itemgetter("occurred_at", "receipt_id"))
    return {"items": items[: params["limit"]]}


async def _of_everybody(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    if not controls_every_run(context.caller.session):
        raise OperationRefused("SCOPE_REQUIRED", {"scope": EVERY_RUN_SCOPE})
    # The entry comes first: a read that nobody can record does not happen.
    async with recorded_effect(context, op.id, params, {}):
        return _listed(params, await _stored(context))


async def handle_receipts_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The caller's own receipts, the oldest first; of everybody for an administrator."""
    if params.get("everybody"):
        return await _of_everybody(context, params, op)
    me, rows = str(context.caller.principal), await _stored(context)
    return _listed(params, [row for row in rows if _owner_of(row[1]) == me])


LedgerStatus = Literal["settled", "refused", "failed"]
LEDGER_OP = "payments.ledger.list"


class LedgerListParams(Params):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None
    status: LedgerStatus | None = None
    created_at_from: str | None = Field(
        default=None, pattern=read_models.INSTANT_PATTERN
    )

    @field_validator("cursor")
    @classmethod
    def _bounded_cursor(cls, value: str | None) -> str | None:
        if (
            value is not None
            and not 1 <= len(value.encode()) <= read_models.MAX_CURSOR_BYTES
        ):
            raise ValueError("cursor outside 1 to 512 bytes")
        return value


def _code_fits(status: str, code: str | None) -> bool:
    """A settled entry has no refusal code and any other has one; of a new state nobody knows."""
    return status == UNKNOWN or (status == "settled") == (code is None)


class LedgerEntry(Params, ForeignWords):
    foreign = ("direction", "status")

    entry_id: str = Field(pattern=read_models.ID_PATTERN)
    direction: Literal["credit", "debit"] | Unknown
    amount: read_models.Decimal
    currency: read_models.Currency
    status: LedgerStatus | Unknown
    refusal_code: str | None = Field(max_length=64)
    at_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def _refusal_code_follows_status(self) -> LedgerEntry:
        if not _code_fits(self.status, self.refusal_code):
            raise ValueError(
                "refusal_code is set exactly when a known status is not settled"
            )
        return self


class LedgerListResult(Params):
    entries: list[LedgerEntry]
    next_cursor: str | None


def _ledger_entries(answer: Any, limit: int) -> list[LedgerEntry]:
    """The provider rows as closed entries in the fixed sort; anything else is unavailable."""
    rows = answer.get("entries") if isinstance(answer, Mapping) else None
    if not isinstance(rows, list) or len(rows) > limit:
        raise unavailable("provider result malformed")
    fields = set(LedgerEntry.model_fields)
    try:
        entries = [
            LedgerEntry.model_validate({k: v for k, v in row.items() if k in fields})
            for row in rows
        ]
    except (ValidationError, AttributeError):
        raise unavailable("provider result malformed") from None
    return sorted(entries, key=lambda entry: (-entry.at_ms, entry.entry_id))


def _ledger_request(
    params: Mapping[str, Any], tenant: str, account: str
) -> tuple[ReadRequest, Mapping[str, Any]]:
    filters = {
        key: params[key] for key in ("status", "created_at_from") if params.get(key)
    }
    position = snapshot = None
    if params.get("cursor") is not None:
        position, snapshot = read_models.decode_cursor(
            params["cursor"],
            op=LEDGER_OP,
            tenant=tenant,
            account=account,
            filters=filters,
        )
    request = ReadRequest(
        tenant=tenant,
        account=account,
        limit=params["limit"],
        position=position,
        snapshot=snapshot,
        filters=filters,
    )
    return request, filters


async def handle_payments_ledger_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The caller's payment ledger as the exchange connector reports it; read only."""
    port, tenant, account = await _authority(context)
    request, filters = _ledger_request(params, tenant, account)
    answer = await port.list_ledger(context, request)
    entries = _ledger_entries(answer, params["limit"])
    onward = answer.get("next_cursor")
    cursor = None
    if isinstance(onward, str):
        cursor = read_models.encode_cursor(
            op=LEDGER_OP,
            tenant=tenant,
            account=account,
            filters=filters,
            position=onward,
            snapshot=str(answer.get("snapshot") or ""),
        )
    return {
        "entries": [entry.model_dump(mode="json") for entry in entries],
        "next_cursor": cursor,
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id=LEDGER_OP,
            summary="List the payment ledger entries of my account, read only",
            examples=("show my payment ledger",),
            params=LedgerListParams,
            result=LedgerListResult,
            handler="arbora.api.ops.finance_receipts.handle_payments_ledger_list",
            scope="finance:read",
        ),
        build_read_op(
            op_id="finance.receipts.list",
            summary="List my DCA, alert and schedule delivery receipts with their state",
            examples=("show the delivery state of my finance alerts",),
            params=ReceiptsListParams,
            result=ReceiptsListResult,
            handler="arbora.api.ops.finance_receipts.handle_receipts_list",
            scope="finance:read",
        ),
    )


specs = operations

__all__ = [
    "LedgerListParams",
    "LedgerListResult",
    "handle_payments_ledger_list",
    "ReceiptsListParams",
    "ReceiptsListResult",
    "handle_receipts_list",
    "operations",
    "specs",
]
