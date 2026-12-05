"""``payments.ledger.list`` serves the exchange ledger read only (ARBORA-DATA-MARKET-R009.8)."""

# ruff: noqa: F811
from __future__ import annotations

from typing import Any

import pytest

from arbora.api.registry import Effect
from tests.api._market_support import MarketServed, capture_with_bindings
from tests.mcp_server._read_port_double import AS_OF, FakeReadPort
from tests.test_served_operation_api import _value, served  # noqa: F401

SETTLED = {
    "entry_id": "l2",
    "direction": "credit",
    "amount": "12.50",
    "currency": "USD",
    "status": "settled",
    "refusal_code": None,
    "at_ms": 2000,
    "provider_only": "x",
}
REFUSED = {
    "entry_id": "l1",
    "direction": "debit",
    "amount": "3",
    "currency": "USD",
    "status": "refused",
    "refusal_code": "INSUFFICIENT_FUNDS",
    "at_ms": 2000,
}
OLDER = {**SETTLED, "entry_id": "l0", "at_ms": 1000}


class LedgerPort(FakeReadPort):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, Any]] = [OLDER, SETTLED, REFUSED]

    async def list_ledger(self, _c: Any, request: Any) -> Any:
        self.calls.append(("list_ledger", request))
        return {
            "as_of": AS_OF,
            "entries": self.rows,
            "next_cursor": "p2",
            "snapshot": "s1",
        }


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch) -> LedgerPort:
    fake = LedgerPort()
    fake.captured = capture_with_bindings(  # type: ignore[attr-defined]
        monkeypatch, {"finance_read_port": fake}
    )
    return fake


@pytest.fixture
def market(
    port: LedgerPort, served: Any, monkeypatch: pytest.MonkeyPatch
) -> MarketServed:
    return MarketServed(port.captured, served, monkeypatch, {})  # type: ignore[attr-defined]


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.8")
def test_ledger_entries_are_closed_and_carry_refusal_code_without_write_path(
    market: MarketServed, port: LedgerPort
) -> None:
    from arbora.api.ops.registry_factory import get_registry  # noqa: PLC0415

    spec = get_registry().get("payments.ledger.list")
    assert spec is not None
    assert spec.effect is Effect.READ and "finance:read" in spec.scopes

    page = _value(
        market.http("payments.ledger.list", {"limit": 5, "status": "refused"})
    )
    assert [e["entry_id"] for e in page["entries"]] == ["l1", "l2", "l0"]
    assert all("provider_only" not in e for e in page["entries"])
    assert page["entries"][0]["refusal_code"] == "INSUFFICIENT_FUNDS"
    assert page["entries"][1]["refusal_code"] is None
    request = port.calls[0][1]
    assert request.tenant == "tenant:one" and request.account == "acct-1"
    assert dict(request.filters) == {"status": "refused"} and request.limit == 5

    onward = market.http(
        "payments.ledger.list",
        {"limit": 5, "status": "refused", "cursor": page["next_cursor"]},
    )
    assert onward.status_code == 200 and port.calls[1][1].position == "p2"
    # A cursor of other filters does not bind.
    assert (
        market.http("payments.ledger.list", {"cursor": page["next_cursor"]}).status_code
        == 400
    )
    mcp = market.mcp("payments.ledger.list", {"limit": 5, "status": "refused"})
    assert mcp["ok"] is True and mcp["result"]["entries"] == page["entries"]

    # Bounds, caller-selected identity and an inconsistent row refuse.
    for body in ({"limit": 0}, {"limit": 101}, {"account": "a"}, {"status": "paid"}):
        assert market.http("payments.ledger.list", body).status_code == 400, body
    port.rows = [{**REFUSED, "refusal_code": None}]
    assert market.http("payments.ledger.list", {}).status_code == 503
    port.rows = [{**SETTLED, "amount": 12.5}]
    assert market.http("payments.ledger.list", {}).status_code == 503
