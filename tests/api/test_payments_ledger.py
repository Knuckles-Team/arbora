"""``payments.ledger.list`` is a closed, read-only page from the exchange connector (ARBORA-DATA-MARKET-R009.8)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import finance_receipts as ledger
from arbora.api.registry import Confirm, Effect
from tests.mcp_server._read_port_double import FakeReadPort

NO_OP: Any = None
SETTLED = {
    "entry_id": "p-2",
    "direction": "debit",
    "amount": "12.50",
    "currency": "USD",
    "status": "settled",
    "refusal_code": None,
    "at_ms": 2000,
}
REFUSED = {
    **SETTLED,
    "entry_id": "p-1",
    "status": "refused",
    "refusal_code": "SPEND_LIMIT_EXCEEDED",
    "at_ms": 1000,
    "connector_only": "dropped",
}


def _context(port: Any) -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant:one", principal="p"),
        services={"finance_read_port": port},
    )


def _tool(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[Any]:
    seen: list[Any] = []

    async def fleet(_context: Any, op_id: str, arguments: Any, **_k: Any) -> Any:
        assert op_id == "fleet.call"
        seen.append(dict(arguments))
        return {"value": answer}

    monkeypatch.setattr(ledger, "invoke_registered", fleet)
    return seen


def _params(**extra: Any) -> dict[str, Any]:
    return {"limit": 50, **extra}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R009.8")
async def test_ledger_entries_are_closed_and_carry_refusal_code_without_write_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _tool(
        monkeypatch, {"entries": [SETTLED, REFUSED], "next_cursor": "after-p-1"}
    )
    port = FakeReadPort()
    page = await ledger.handle_payments_ledger_list(
        _context(port), _params(status="settled", created_at_from=5), NO_OP
    )
    assert seen[0] == {
        "server": "emerald-exchange",
        "tool": "emerald_payments_list_payments",
        "arguments": {"limit": 50, "status": "settled", "created_at_from": 5},
    }
    assert set(page) == {"entries", "next_cursor"}
    assert [e["entry_id"] for e in page["entries"]] == ["p-2", "p-1"]
    assert set(page["entries"][0]) == set(ledger.LedgerEntry.model_fields)
    assert page["entries"][0]["refusal_code"] is None
    assert page["entries"][1]["refusal_code"] == "SPEND_LIMIT_EXCEEDED"
    # The next cursor is bound to scope and filters: it replays only there.
    again = _tool(monkeypatch, {"entries": [], "next_cursor": None})
    await ledger.handle_payments_ledger_list(
        _context(port),
        _params(status="settled", created_at_from=5, cursor=page["next_cursor"]),
        NO_OP,
    )
    assert again[0]["arguments"]["cursor"] == "after-p-1"
    with pytest.raises(OperationRefused) as other:
        await ledger.handle_payments_ledger_list(
            _context(port), _params(cursor=page["next_cursor"]), NO_OP
        )
    assert other.value.code == "INVALID_ARGUMENT"
    # The operation is a read: no confirmation, no effect.
    (spec,) = (o for o in ledger.operations() if o.id == "payments.ledger.list")
    assert spec.scopes == {"finance:read"} and spec.confirm is Confirm.NONE
    assert spec.effect is Effect.READ


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R009.8")
async def test_malformed_or_misordered_or_unbound_ledgers_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for bad in (
        {"entries": [{**SETTLED, "amount": 12.5}]},
        {"entries": [{**SETTLED, "currency": "usd"}]},
        {"entries": [{**SETTLED, "direction": "sideways"}]},
        {"entries": [{**SETTLED, "refusal_code": "X"}]},
        {"entries": [{**REFUSED, "refusal_code": None}]},
        {"entries": [REFUSED, SETTLED]},
        {"entries": "none"},
        {"error": "tool unavailable"},
    ):
        _tool(monkeypatch, bad)
        with pytest.raises(OperationRefused) as refused:
            await ledger.handle_payments_ledger_list(
                _context(FakeReadPort()), _params(), NO_OP
            )
        assert refused.value.code == "UNAVAILABLE"
    _tool(monkeypatch, {"error": "POLICY_DENIED"})
    with pytest.raises(OperationRefused) as denied:
        await ledger.handle_payments_ledger_list(
            _context(FakeReadPort()), _params(), NO_OP
        )
    assert denied.value.code == "POLICY_DENIED"
    # An unverified account binding refuses before any connector call.
    seen = _tool(monkeypatch, {"entries": []})
    with pytest.raises(OperationRefused) as unbound:
        await ledger.handle_payments_ledger_list(
            _context(FakeReadPort(bindings={})), _params(), NO_OP
        )
    assert unbound.value.code == "UNAVAILABLE" and seen == []
    for bad_params in (
        {"limit": 0},
        {"limit": 101},
        {"status": "x"},
        {"cursor": "x" * 513},
        {"cursor": ""},
    ):
        with pytest.raises(ValidationError):
            ledger.LedgerListParams(**bad_params)
