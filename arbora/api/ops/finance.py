"""Position and paper-trading operations on the caller's account (ARBORA-OPS-R017.2).

A person acts for themselves: each operation runs with the caller's own rights. The
handler asks the venue which account it has verified for this caller and compares it
with ``account_id`` first. Any other account is refused ``SUBJECT_ACCESS_DENIED``
before a position is read or an order is sent; a request that names an owner is
refused ``INVALID_ARGUMENT``. The handlers reach the venue only through the governed
fleet call.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field, field_validator

from arbora.api.domain.finance import guides, read_models
from arbora.api.domain.finance.fleet_read_port import ReadRequest
from arbora.api.domain.finance.order_outlet import paper_order_scope
from arbora.api.domain.finance.venue_capabilities import GUIDE, ORDERS_SUBMIT, PORTFOLIO
from arbora.api.domain.fleet.fleet_tool_call import capability_providers
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, bound_service, build_read_op
from arbora.api.ops.nested_invoke import (
    capability_call,
    invoke_capability,
    invoke_registered,
    tool_payload,
)
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    Idempotency,
    OpSpec,
    PrincipalRule,
    Verb,
)
from arbora.core.capability_binding import Binding

#: The venue connector server and its tools, reached through ``fleet.call``.
READ_SCOPE = "finance:read"
PAPER_SCOPE = "finance:propose-order"
#: The one order mode that arbora sends (ARBORA-DATA-MARKET-R003.10).
PAPER_MODE = "paper"
#: Replay owner of the paper order: the effect journal settles it once per request.
EXTERNAL_EFFECT = ("orders.paper_submit",)
_ID = Field(min_length=1, max_length=128)


class PositionsListParams(Params):
    account_id: str = _ID


class PaperSubmitParams(Params):
    account_id: str = _ID
    symbol: str = Field(min_length=1, max_length=64)
    side: str = Field(pattern="^(buy|sell)$")
    qty: float = Field(gt=0)
    order_type: str = Field(default="market", pattern="^(market|limit)$")
    limit_price: float = Field(default=0.0, ge=0)
    mode: str = Field(default="paper", max_length=16)


_RESOURCE_ID = Field(pattern=read_models.ID_PATTERN)
_INSTANT = Field(default=None, pattern=read_models.INSTANT_PATTERN)
_STATUS = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9._-]{0,31}$")


class _PageParams(Params):
    """List and search: a bounded page and an opaque cursor, under a fixed server sort."""

    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None

    @field_validator("cursor")
    @classmethod
    def _bounded_cursor(cls, value: str | None) -> str | None:
        if (
            value is not None
            and not 1 <= len(value.encode()) <= read_models.MAX_CURSOR_BYTES
        ):
            raise ValueError("cursor outside 1 to 512 bytes")
        return value


class _SearchParams(Params):
    query: str

    @field_validator("query")
    @classmethod
    def _nfc_query(cls, value: str) -> str:
        if unicodedata.normalize("NFC", value) != value:
            raise ValueError("query must be NFC")
        if not 1 <= len(value.encode()) <= 200:
            raise ValueError("query outside 1 to 200 bytes")
        return value


class _MarketFilters(Params):
    event_id: str | None = Field(default=None, pattern=read_models.ID_PATTERN)
    status: str | None = _STATUS
    starts_at_from: str | None = _INSTANT
    starts_at_to: str | None = _INSTANT
    ends_at_from: str | None = _INSTANT
    ends_at_to: str | None = _INSTANT


class _EventFilters(Params):
    status: str | None = _STATUS
    starts_at_from: str | None = _INSTANT
    starts_at_to: str | None = _INSTANT
    ends_at_from: str | None = _INSTANT
    ends_at_to: str | None = _INSTANT


class _OrderFilters(Params):
    market_id: str | None = Field(default=None, pattern=read_models.ID_PATTERN)
    status: str | None = _STATUS
    side: Literal["buy", "sell"] | None = None
    created_at_from: str | None = _INSTANT
    created_at_to: str | None = _INSTANT


class MarketsListParams(_PageParams, _MarketFilters):
    class_key: str | None = Field(default=None, pattern=read_models.CLASS_KEY_PATTERN)


class MarketsSearchParams(_SearchParams, _PageParams, _MarketFilters):
    pass


class MarketsGetParams(Params):
    market_id: str = _RESOURCE_ID


class EventsListParams(_PageParams, _EventFilters):
    pass


class EventsSearchParams(_SearchParams, _PageParams, _EventFilters):
    pass


class EventsGetParams(Params):
    event_id: str = _RESOURCE_ID


class OrdersListParams(_PageParams, _OrderFilters):
    pass


class OrdersSearchParams(_SearchParams, _PageParams, _OrderFilters):
    pass


class OrdersGetParams(Params):
    order_id: str = _RESOURCE_ID


class FinanceReply(Params):
    value: dict[str, Any]


async def venue_call(
    context: Any, capability: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """The venue's answer to one capability call (ARBORA-FLEET-R121)."""
    return (await venue_call_bound(context, capability, arguments))[1]


async def venue_call_bound(
    context: Any,
    capability: str,
    arguments: dict[str, Any],
    **options: Callable[[Binding], None],
) -> tuple[Binding, dict[str, Any]]:
    """The provider that answered and its answer, as an object."""
    binding, reply = await invoke_capability(
        context, capability, arguments, invoke_registered, **options
    )
    value = tool_payload(reply)
    if isinstance(value, list):
        value = {"items": value}
    if not isinstance(value, Mapping) or set(value) == {"error"}:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": f"the venue did not answer {capability}"}
        )
    return binding, dict(value)


async def handle_positions_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The open positions of the caller's own account."""
    await _require_own_account(context, params)
    answer = await venue_call(context, PORTFOLIO, {})
    return {"value": {"account_id": params["account_id"], **answer}}


def _obeys_paper(binding: Binding) -> None:
    """Refuse a venue tool that does not declare the paper mode, before any call.

    The answer alone is too late a proof: a tool that ignores the mode has already
    placed the order when it answers.
    """
    if not binding.obeys_mode(PAPER_MODE):
        raise OperationRefused(
            "CAPABILITY_UNAVAILABLE",
            {
                "reason": "ORDER_MODE_NOT_DECLARED",
                "capability": ORDERS_SUBMIT,
                "server": binding.server,
                "tool": binding.tool,
                "connector_change": (
                    "the capability entry of the order tool must name "
                    '"modes": ["paper"] and take the \'mode\' argument'
                ),
            },
        )


def _paper_proof(answer: Mapping[str, Any]) -> None:
    """Refuse an answer that does not prove the order went to a paper account."""
    if answer.get("mode") != "paper":
        raise OperationRefused(
            "UNAVAILABLE",
            {
                "reason": "the venue answer does not prove a paper account",
                "outcome": "uncertain",
                "connector_change": (
                    "the order tool must take a required 'mode' argument, refuse a "
                    "live account for 'paper', and answer with mode 'paper'"
                ),
            },
        )


def _paper_order_arguments(params: Mapping[str, Any]) -> dict[str, Any]:
    if params.get("mode", "paper") != "paper":
        raise OperationRefused("POLICY_DENIED", {"reason": "paper mode only"})
    return {
        "mode": PAPER_MODE,
        "symbol": params["symbol"],
        "side": params["side"],
        "qty": params["qty"],
        "order_type": params.get("order_type", "market"),
        "limit_price": params.get("limit_price", 0.0),
    }


async def paper_order_call(context: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The connector call that submits one paper order, or its refusal."""
    arguments = _paper_order_arguments(params)
    binding, call = await capability_call(context, ORDERS_SUBMIT, arguments)
    _obeys_paper(binding)
    return call


async def handle_orders_paper_submit(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Submit one paper order for the own account; a live or unknown mode is refused."""
    arguments = _paper_order_arguments(params)
    await _require_own_account(context, params)
    with paper_order_scope():
        _, answer = await venue_call_bound(
            context, ORDERS_SUBMIT, arguments, require=_obeys_paper
        )
    _paper_proof(answer)
    return {"value": {"account_id": params["account_id"], **answer}}


#: Per resource kind: the filters it accepts and the projection of its page and record.
_READS: Mapping[str, Any] = MappingProxyType(
    {
        "market": (
            (
                "event_id",
                "class_key",
                "status",
                "starts_at_from",
                "starts_at_to",
                "ends_at_from",
                "ends_at_to",
            ),
            read_models.project_market_page,
            read_models.project_market,
            "market_id",
        ),
        "event": (
            ("status", "starts_at_from", "starts_at_to", "ends_at_from", "ends_at_to"),
            read_models.project_event_page,
            read_models.project_event,
            "event_id",
        ),
        "order": (
            ("market_id", "status", "side", "created_at_from", "created_at_to"),
            read_models.project_order_page,
            read_models.project_order,
            "order_id",
        ),
    }
)


async def _authority(context: Any) -> tuple[Any, str, str]:
    """The read port, tenant and verified account, resolved before any provider read.

    Tenant and account come from verified authority and the port's binding
    authority, never from a request field. An unbound port or an unverified
    binding refuses ``UNAVAILABLE`` and has made no provider read.
    """
    tenant = getattr(context.caller, "tenant", None)
    if not isinstance(tenant, str) or not tenant:
        raise OperationRefused("UNAVAILABLE", {"reason": "finance authority absent"})
    port = bound_service(
        context, "finance_read_port", reason="the finance read port is not composed"
    )
    account = await port.account_binding(context, tenant)
    if not isinstance(account, str) or not account:
        raise OperationRefused("UNAVAILABLE", {"reason": "account binding unverified"})
    return port, tenant, account


async def _require_own_account(context: Any, params: Mapping[str, Any]) -> None:
    """Refuse an account that the venue has not verified for this caller."""
    _port, _tenant, account = await _authority(context)
    if params["account_id"] != account:
        raise OperationRefused("SUBJECT_ACCESS_DENIED")


async def _page(
    context: Any, params: Mapping[str, Any], kind: str, mode: str, op_id: str
) -> dict[str, Any]:
    filter_keys, project_page, _project, _id = _READS[kind]
    port, tenant, account = await _authority(context)
    filters = {key: params[key] for key in filter_keys if params.get(key) is not None}
    position = snapshot = None
    if params.get("cursor") is not None:
        position, snapshot = read_models.decode_cursor(
            params["cursor"], op=op_id, tenant=tenant, account=account, filters=filters
        )
    request = ReadRequest(
        tenant=tenant,
        account=account,
        limit=params["limit"],
        position=position,
        snapshot=snapshot,
        filters=filters,
        query=params.get("query") if mode == "search" else None,
    )
    answer = await getattr(port, f"{mode}_{kind}s")(context, request)
    onward = answer.get("next_cursor") if isinstance(answer, Mapping) else None
    cursor = None
    if isinstance(onward, str):
        cursor = read_models.encode_cursor(
            op=op_id,
            tenant=tenant,
            account=account,
            filters=filters,
            position=onward,
            snapshot=str(answer.get("snapshot") or ""),
        )
    return project_page(answer, limit=params["limit"], cursor=cursor)


async def _one(context: Any, params: Mapping[str, Any], kind: str) -> dict[str, Any]:
    _keys, _page_projection, project, id_key = _READS[kind]
    port, tenant, account = await _authority(context)
    request = ReadRequest(tenant=tenant, account=account, resource_id=params[id_key])
    return project(await getattr(port, f"get_{kind}")(context, request))


async def handle_markets_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _page(context, params, "market", "list", "markets.list")


async def handle_markets_search(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _page(context, params, "market", "search", "markets.search")


async def handle_markets_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _one(context, params, "market")


async def handle_events_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _page(context, params, "event", "list", "events.list")


async def handle_events_search(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _page(context, params, "event", "search", "events.search")


async def handle_events_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _one(context, params, "event")


async def handle_orders_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _page(context, params, "order", "list", "orders.list")


async def handle_orders_search(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _page(context, params, "order", "search", "orders.search")


async def handle_orders_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _one(context, params, "order")


#: ``(op id, params model, result model, summary, example)``; the handler is ``handle_<op id>``.
_READ_OPS: tuple[tuple[str, type[Params], type[Any], str, str], ...] = (
    (
        "markets.list",
        MarketsListParams,
        read_models.MarketPage,
        "List markets",
        "list the open markets",
    ),
    (
        "markets.search",
        MarketsSearchParams,
        read_models.MarketPage,
        "Search markets by text",
        "search markets for a phrase",
    ),
    (
        "markets.get",
        MarketsGetParams,
        read_models.MarketGet,
        "Read one market by id",
        "show this market",
    ),
    (
        "events.list",
        EventsListParams,
        read_models.EventPage,
        "List events",
        "list the upcoming events",
    ),
    (
        "events.search",
        EventsSearchParams,
        read_models.EventPage,
        "Search events by text",
        "search events for a phrase",
    ),
    (
        "events.get",
        EventsGetParams,
        read_models.EventGet,
        "Read one event by id",
        "show this event",
    ),
    (
        "orders.list",
        OrdersListParams,
        read_models.OrderPage,
        "List orders",
        "list my orders",
    ),
    (
        "orders.search",
        OrdersSearchParams,
        read_models.OrderPage,
        "Search orders by text",
        "search my orders for a phrase",
    ),
    (
        "orders.get",
        OrdersGetParams,
        read_models.OrderGet,
        "Read one order by id",
        "show this order",
    ),
)


class GuideGetParams(Params):
    pass


async def handle_guide_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The finance guide's revision header and body digest, from the venue's skill resource."""
    binding = (await capability_providers(context, GUIDE))[0]
    resource = await invoke_registered(
        context,
        "fleet.resources.read",
        {"server": binding.server, "uri": binding.uri},
    )
    return guides.project_guide(resource)


def read_operations() -> tuple[OpSpec, ...]:
    """The nine read-only marketplace operations under ``finance:read``."""
    return (
        *(
            build_read_op(
                op_id=op_id,
                summary=summary,
                examples=(example,),
                params=params,
                result=result,
                handler=f"arbora.api.ops.finance.handle_{op_id.replace('.', '_')}",
                scope=READ_SCOPE,
            )
            for op_id, params, result, summary, example in _READ_OPS
        ),
        build_read_op(
            op_id="finance.guide.get",
            summary="Read the finance guide revision, reviewer and source cards",
            examples=("which revision of the trading guide is in force",),
            params=GuideGetParams,
            result=guides.GuideProjection,
            handler="arbora.api.ops.finance.handle_guide_get",
            scope=READ_SCOPE,
        ),
    )


def _account_op(op_id: str, **fields: Any) -> OpSpec:
    return OpSpec(
        id=op_id,
        binding=Composite(
            handler=f"arbora.api.ops.finance.handle_{op_id.replace('.', '_')}"
        ),
        principals=PrincipalRule.HUMAN_UNDELEGATED,
        result=FinanceReply,
        **fields,
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        *read_operations(),
        _account_op(
            "positions.list",
            verb=Verb.ASK,
            summary="List the open positions of an account the caller owns",
            examples=("show my open positions",),
            params=PositionsListParams,
            scopes=frozenset({READ_SCOPE}),
            effect=Effect.READ,
        ),
        _account_op(
            "orders.paper_submit",
            verb=Verb.ACT,
            summary="Submit a paper order for an account the caller owns",
            examples=("paper trade this symbol",),
            params=PaperSubmitParams,
            scopes=frozenset({READ_SCOPE, PAPER_SCOPE}),
            effect=Effect.WRITE,
            confirm=Confirm.PLAN,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
    )


specs = operations

__all__ = [
    "EXTERNAL_EFFECT",
    "handle_orders_paper_submit",
    "handle_positions_list",
    "operations",
    "specs",
]
