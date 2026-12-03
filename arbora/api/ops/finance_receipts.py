"""Finance delivery receipts read (ARBORA-DATA-MARKET-R009.4) and payments ledger read (R009.8).

``finance.receipts.list`` forwards the engine ``FinanceReceiptList`` method for
the caller's tenant. The engine owns the receipt, its delivery machine and the
order of the list; Arbora keeps no receipt store and writes nothing. A receipt
id is a hash of the tenant, kind and idempotency key, so one receipt is one
item and a channel retry raises ``attempt`` without adding an item.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from arbora.api.domain.finance import read_models
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.ops.finance import VENUE_SERVER, _authority
from arbora.api.ops.nested_invoke import invoke_registered
from arbora.api.registry import OpSpec

ReceiptKind = Literal["alert_delivery", "schedule_run", "dca_proposal"]
ReceiptState = Literal["due", "claimed", "delivered", "completed", "missed", "failed"]


class ReceiptsListParams(Params):
    kind: ReceiptKind | None = None
    state: ReceiptState | None = None
    limit: int = Field(default=50, ge=1, le=200)


class ReceiptItem(Params):
    receipt_id: str
    event_id: str
    kind: str
    state: ReceiptState
    mode: str
    occurred_at: str
    channel: str
    attempt: int = Field(ge=1)


class ReceiptsListResult(Params):
    items: list[ReceiptItem]


def _item(view: Any) -> dict[str, Any]:
    try:
        return {
            "receipt_id": view["receipt_id"],
            "event_id": view["event_id"],
            "kind": view["receipt_kind"],
            "state": view["receipt_state"],
            "mode": view["mode"],
            "occurred_at": view["recorded_at"],
            "channel": view["channel"],
            "attempt": view["attempt"],
        }
    except (KeyError, TypeError):
        raise unavailable("engine result malformed") from None


async def handle_receipts_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The caller tenant's receipts, as the engine orders and limits them."""
    request: dict[str, Any] = {
        "tenant_key": str(context.caller.tenant),
        "limit": params["limit"],
    }
    for key in ("kind", "state"):
        if params.get(key) is not None:
            request[key] = params[key]
    page = await engine_send(context, "FinanceReceiptList", request)
    rows = page.get("receipts") if isinstance(page, Mapping) else None
    if not isinstance(rows, list):
        raise unavailable("engine result malformed")
    return {"items": [_item(row) for row in rows]}


#: The exchange connector tool that lists the caller's payment records.
LEDGER_TOOL = "emerald_payments_list_payments"
LedgerStatus = Literal["settled", "refused", "failed"]
_CODE = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")]


class LedgerListParams(Params):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None
    status: LedgerStatus | None = None
    created_at_from: int | None = Field(default=None, ge=0)

    @field_validator("cursor")
    @classmethod
    def _bounded_cursor(cls, value: str | None) -> str | None:
        if (
            value is not None
            and not 1 <= len(value.encode()) <= read_models.MAX_CURSOR_BYTES
        ):
            raise ValueError("cursor outside 1 to 512 bytes")
        return value


class LedgerEntry(Params):
    entry_id: str = Field(pattern=read_models.ID_PATTERN)
    direction: Literal["credit", "debit"]
    amount: read_models.Decimal
    currency: read_models.Currency
    status: LedgerStatus
    refusal_code: _CODE | None
    at_ms: int = Field(ge=0)

    @model_validator(mode="after")
    def _code_iff_not_settled(self) -> LedgerEntry:
        if (self.status == "settled") != (self.refusal_code is None):
            raise ValueError("refusal_code is set exactly when status is not settled")
        return self


class LedgerListResult(Params):
    entries: list[LedgerEntry]
    next_cursor: str | None = Field(max_length=read_models.MAX_CURSOR_BYTES)


def _tool_answer(reply: Any) -> Mapping[str, Any]:
    value = reply.get("value", reply) if isinstance(reply, Mapping) else reply
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    if isinstance(value, Mapping) and isinstance(value.get("error"), str):
        if value["error"] == "POLICY_DENIED":
            raise OperationRefused("POLICY_DENIED")
        raise OperationRefused("UNAVAILABLE", {"reason": "the ledger tool refused"})
    if not isinstance(value, Mapping):
        raise OperationRefused("UNAVAILABLE", {"reason": "ledger result malformed"})
    return value


_LEDGER_OP = "payments.ledger.list"
_LEDGER_FILTERS = ("status", "created_at_from")


def _ledger_entries(answer: Mapping[str, Any], limit: int) -> list[LedgerEntry]:
    """The connector's rows as closed entries, in the stated sort order."""
    malformed = OperationRefused("UNAVAILABLE", {"reason": "ledger result malformed"})
    rows = answer.get("entries")
    if not isinstance(rows, list) or len(rows) > limit:
        raise malformed
    keys = set(LedgerEntry.model_fields)
    try:
        entries = [
            LedgerEntry.model_validate({k: row[k] for k in keys if k in row})
            for row in rows
        ]
    except (ValidationError, TypeError):
        raise malformed from None
    order = [(-e.at_ms, e.entry_id) for e in entries]
    if order != sorted(order):
        raise OperationRefused("UNAVAILABLE", {"reason": "ledger result out of order"})
    return entries


async def handle_payments_ledger_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One page of the caller's payment ledger, as the exchange connector orders it."""
    _port, tenant, account = await _authority(context)
    scope = {"op": _LEDGER_OP, "tenant": tenant, "account": account}
    filters = {k: params[k] for k in _LEDGER_FILTERS if params.get(k) is not None}
    arguments: dict[str, Any] = {"limit": params["limit"], **filters}
    if params.get("cursor") is not None:
        arguments["cursor"], _ = read_models.decode_cursor(
            params["cursor"], filters=filters, **scope
        )
    reply = await invoke_registered(
        context,
        "fleet.call",
        {"server": VENUE_SERVER, "tool": LEDGER_TOOL, "arguments": arguments},
    )
    answer = _tool_answer(reply)
    entries = _ledger_entries(answer, params["limit"])
    onward = answer.get("next_cursor")
    cursor = None
    if isinstance(onward, str):
        cursor = read_models.encode_cursor(
            filters=filters, position=onward, snapshot="", **scope
        )
    return LedgerListResult(entries=entries, next_cursor=cursor).model_dump()


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="finance.receipts.list",
            summary="List DCA, alert and schedule delivery receipts with their state",
            examples=("show the delivery state of my finance alerts",),
            params=ReceiptsListParams,
            result=ReceiptsListResult,
            handler="arbora.api.ops.finance_receipts.handle_receipts_list",
            scope="finance:read",
        ),
        build_read_op(
            op_id="payments.ledger.list",
            summary="List the caller's payment ledger entries, newest first",
            examples=("show my recent payments and any refused ones",),
            params=LedgerListParams,
            result=LedgerListResult,
            handler="arbora.api.ops.finance_receipts.handle_payments_ledger_list",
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
