"""The marketplace read port and its fleet adapter (ARBORA-DATA-MARKET-R003.6).

``FinanceReadPort`` is the one upstream contract of the nine marketplace reads. A
request carries the tenant and account Arbora already resolved from verified
authority, never a caller parameter. ``FleetFinanceReadPort`` implements it over
the governed fleet call of the venue connector, so the reads reach the venue only
through the admitted tool surface; no provider client is imported here. The port
has no order method: a read cannot reach a submission or reserve an effect.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from arbora.api.domain.finance.venue_capabilities import ACCOUNT_BINDING, READS


class ReadRequest(BaseModel):
    """One typed read, already bound to the verified tenant and account."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant: str
    account: str
    limit: int | None = None
    position: str | None = None
    snapshot: str | None = None
    filters: Mapping[str, Any] = {}
    query: str | None = None
    resource_id: str | None = None


Answer = Mapping[str, Any]


class FinanceReadPort(Protocol):
    """The nine typed reads and the one account binding authority."""

    async def account_binding(self, context: Any, tenant: str) -> str | None:
        """The account verified for ``tenant``, or ``None`` when unverified."""

    async def list_markets(self, context: Any, request: ReadRequest) -> Answer: ...

    async def search_markets(self, context: Any, request: ReadRequest) -> Answer: ...

    async def get_market(self, context: Any, request: ReadRequest) -> Answer: ...

    async def list_events(self, context: Any, request: ReadRequest) -> Answer: ...

    async def search_events(self, context: Any, request: ReadRequest) -> Answer: ...

    async def get_event(self, context: Any, request: ReadRequest) -> Answer: ...

    async def list_orders(self, context: Any, request: ReadRequest) -> Answer: ...

    async def search_orders(self, context: Any, request: ReadRequest) -> Answer: ...

    async def get_order(self, context: Any, request: ReadRequest) -> Answer: ...

    async def list_ledger(self, context: Any, request: ReadRequest) -> Answer:
        """The account's payment ledger page (ARBORA-DATA-MARKET-R009.8)."""


def _arguments(request: ReadRequest) -> dict[str, Any]:
    """The tool arguments of one read; an unset field stays unset."""
    # The tenant is the caller's own, carried by the governed fleet call; a tenant
    # field in the arguments would be a caller-asserted authority, so none is sent.
    body: dict[str, Any] = {"account": request.account}
    for key in ("limit", "position", "snapshot", "query", "resource_id"):
        value = getattr(request, key)
        if value is not None:
            body[key] = value
    # The venue's list tools take each filter as a parameter of its own.
    body.update(request.filters)
    return body


def _answer(value: Any) -> Any:
    """The venue's answer as an object: a list is wrapped as its items."""
    return {"items": value} if isinstance(value, list) else value


def _verified_account(answer: Mapping[str, Any]) -> str | None:
    """The account of an account snapshot whose binding state is verified, else ``None``."""
    records = answer.get("items")
    record = records[0] if isinstance(records, list) and records else answer
    if not isinstance(record, Mapping):
        return None
    account, fields = record.get("account_id"), record.get("fields")
    state = fields.get("accountBindingState") if isinstance(fields, Mapping) else None
    if str(state).strip('"') == "verified" and isinstance(account, str) and account:
        return account
    return None


class FleetFinanceReadPort:
    """The port over the governed fleet call of the venue connector."""

    async def _call(
        self, context: Any, capability: str, arguments: dict[str, Any]
    ) -> Any:
        from arbora.api.invoke.pipeline import OperationRefused
        from arbora.api.ops.nested_invoke import (
            invoke_capability,
            invoke_registered,
            tool_payload,
        )

        # One operation reads the account first and then calls the venue again. Each
        # call has a key of its own, so its audit entry is not taken for the other's.
        invoke = partial(invoke_registered, key_suffix=capability)
        _binding, reply = await invoke_capability(
            context, capability, arguments, invoke
        )
        value = _answer(tool_payload(reply))
        if not isinstance(value, Mapping) or set(value) == {"error"}:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the venue did not answer the read"}
            )
        return value

    async def account_binding(self, context: Any, tenant: str) -> str | None:
        return _verified_account(await self._call(context, ACCOUNT_BINDING, {}))

    async def _read(
        self,
        context: Any,
        method: Literal[
            "list_markets",
            "search_markets",
            "get_market",
            "list_events",
            "search_events",
            "get_event",
            "list_orders",
            "search_orders",
            "get_order",
            "list_ledger",
        ],
        request: ReadRequest,
    ) -> Answer:
        return await self._call(context, READS[method], _arguments(request))

    async def list_markets(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "list_markets", request)

    async def search_markets(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "search_markets", request)

    async def get_market(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "get_market", request)

    async def list_events(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "list_events", request)

    async def search_events(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "search_events", request)

    async def get_event(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "get_event", request)

    async def list_orders(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "list_orders", request)

    async def search_orders(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "search_orders", request)

    async def get_order(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "get_order", request)

    async def list_ledger(self, context: Any, request: ReadRequest) -> Answer:
        return await self._read(context, "list_ledger", request)


__all__ = ["FinanceReadPort", "FleetFinanceReadPort", "ReadRequest"]
