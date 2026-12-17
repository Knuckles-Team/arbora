"""Every venue call arbora makes fits the tools the connector serves today.

The tool list and parameters in ``_venue_declared.SERVED`` are what the connector's
live tool list reports. Each caller below is run, and every call it sends is checked
against that list: a served tool, only served parameters, every required one given.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.finance.fleet_read_port import FleetFinanceReadPort, ReadRequest
from arbora.api.ops import finance
from tests.finance import _venue_declared as venue

ANSWERS: dict[str, Any] = {
    "emerald_exchange_get_account_snapshot": [
        {"account_id": "acct-1", "fields": {"accountBindingState": '"verified"'}}
    ],
    "emerald_exchange_get_positions": [{"symbol": "AAPL", "qty": 2}],
    "emerald_exchange_get_quote": {"symbol": "VTI", "last": 250.0},
    "emerald_exchange_list_orders": [{"order_id": "o1"}],
    "emerald_exchange_search_orders": [{"order_id": "o1"}],
    "emerald_exchange_get_order": {"order_id": "o1"},
    "emerald_orders_cancel": {"order_id": "o1", "cancelled": True},
    "emerald_payments_list_payments": {"payments": []},
}


def _fleet(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def call(_context: Any, _op: str, arguments: Any, **_k: Any) -> Any:
        tool, given = arguments["tool"], dict(arguments["arguments"])
        venue.check_call(tool, given)
        sent.append((tool, given))
        return {"value": ANSWERS[tool]}

    monkeypatch.setattr(finance, "invoke_registered", call)
    from arbora.api.ops import nested_invoke

    monkeypatch.setattr(nested_invoke, "invoke_registered", call)
    return sent


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R121")
async def test_the_read_port_and_account_binding_fit_the_served_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _fleet(monkeypatch)
    context = venue.context()
    port = FleetFinanceReadPort()
    assert await port.account_binding(context, "t1") == "acct-1"
    request = ReadRequest(
        tenant="t1", account="acct-1", limit=5, filters={"status": "open"}
    )
    await port.list_orders(context, request)
    await port.search_orders(context, request.model_copy(update={"query": "x"}))
    await port.list_ledger(context, ReadRequest(tenant="t1", account="acct-1", limit=5))
    await port.get_order(
        context, ReadRequest(tenant="t1", account="acct-1", resource_id="o1")
    )
    assert [tool for tool, _ in sent] == [
        "emerald_exchange_get_account_snapshot",
        "emerald_exchange_list_orders",
        "emerald_exchange_search_orders",
        "emerald_payments_list_payments",
        "emerald_exchange_get_order",
    ]
    assert sent[1][1] == {"limit": 5, "status": "open"}
    assert sent[3][1] == {"limit": 5}
    assert sent[4][1] == {"order_id": "o1"}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R121")
async def test_an_unverified_snapshot_binds_no_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def call(_context: Any, _op: str, arguments: Any, **_k: Any) -> Any:
        return {"value": [{"account_id": "acct-1", "fields": {}}]}

    from arbora.api.ops import nested_invoke

    monkeypatch.setattr(nested_invoke, "invoke_registered", call)
    assert await FleetFinanceReadPort().account_binding(venue.context(), "t1") is None


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R121")
async def test_positions_quote_and_cancel_fit_the_served_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.domain.finance.venue_capabilities import MARKET_DATA, ORDERS_CANCEL

    sent = _fleet(monkeypatch)
    context = venue.context()
    op = SimpleNamespace()
    await finance.handle_positions_list(context, {"account_id": "a"}, op)
    await finance.venue_call(context, MARKET_DATA, {"symbol": "VTI"})
    await finance.venue_call(context, ORDERS_CANCEL, {"order_id": "o1"})
    assert [tool for tool, _ in sent] == [
        "emerald_exchange_get_positions",
        "emerald_exchange_get_quote",
        "emerald_orders_cancel",
    ]
