"""``finance.receipts.list`` reads engine receipts over HTTP and MCP (ARBORA-DATA-MARKET-R009.4)."""

from __future__ import annotations

from operator import itemgetter
from typing import Any

import pytest

from arbora.api.ops import finance_receipts
from arbora.run_origin import agent_run
from tests.api._served_support import (
    McpAsk,
    capture_invocation,
    person,
    route_methods,
)
from tests.test_served_operation_api import _call, _value, served  # noqa: F401

TENANT = "tenant:one"
ADMIN = "fixture-administrator"
ANN, BOB = "person:one", "person:two"


def _row(
    node: str, *said: str, tenant: str = TENANT, writer: str = "", owner: str = ANN
) -> tuple[str, dict[str, Any]]:
    kind, state, event, mode, day = said
    # The engine names the person who wrote a row, and nobody for a row of the process.
    written = {"_owner_id": writer} if writer else {}
    return node, {
        "type": "FinanceReceipt",
        "receiptKind": kind,
        "receiptState": state,
        "tenantKey": tenant,
        "receiptEventId": event,
        "receiptMode": mode,
        "receiptChannel": "chat",
        "receiptAttempt": 2,
        "recordedAt": f"2026-11-{day}T06:00:00Z",
        "owner": owner,
        **written,
    }


ROWS = [
    _row("r2", "dca_proposal", "failed", "p:1:d", "paper", "02"),
    _row("r1", "alert_delivery", "completed", "e1", "live", "01"),
    _row("r3", "alert_delivery", "due", "x", "live", "03", tenant="tenant:two"),
    _row("r4", "alert_delivery", "due", "e2", "live", "04", owner=BOB),
    # A person writes a receipt and calls it somebody else's: it stays the writer's.
    _row("r5", "alert_delivery", "due", "e3", "live", "05", writer=BOB),
]


class Engine:
    """The receipts as the engine lists them, by node id and page by page."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        #: The audit ledger of the same engine; the fixture binds it.
        self.ledger: Any = None
        self.rows = sorted(ROWS, key=itemgetter(0))

    def __call__(self, params: dict[str, Any], _principal: str) -> Any:
        self.requests.append(params)
        after = params.get("after") or ""
        return [row for row in self.rows if row[0] > after][: params["limit"]]


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> Any:
    return capture_invocation(monkeypatch)


@pytest.fixture
def app(captured: Any, served: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    invocation = captured
    app, client = served
    engine = Engine()
    engine.ledger = client.admin
    route_methods(
        client,
        {"GetNodesByLabel": engine},
        monkeypatch,
        {
            "fixture-verified": person("one", extra_scopes=("finance:read",)),
            ADMIN: person("two", extra_scopes=("finance:read", "ops:admin")),
        },
    )
    return app, engine, invocation, monkeypatch


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
def test_states_filter_by_tenant_and_paper_stays_paper(app: Any) -> None:
    http, _engine, _invocation, _mp = app
    everything = _value(_call(http, "finance.receipts.list", {}))
    assert [i["receipt_id"] for i in everything["items"]] == ["r1", "r2"]
    assert everything["items"][0] == {
        "receipt_id": "r1",
        "event_id": "e1",
        "kind": "alert_delivery",
        "state": "completed",
        "mode": "live",
        "occurred_at": "2026-11-01T06:00:00Z",
        "channel": "chat",
        "attempt": 2,
    }
    assert everything["items"][1]["mode"] == "paper"
    failed = _value(_call(http, "finance.receipts.list", {"state": "failed"}))
    assert [i["receipt_id"] for i in failed["items"]] == ["r2"]
    dca = _value(_call(http, "finance.receipts.list", {"kind": "dca_proposal"}))
    assert [i["kind"] for i in dca["items"]] == ["dca_proposal"]


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
def test_bad_arguments_are_refused_and_the_mcp_twin_reads(app: Any) -> None:
    http, _engine, invocation, monkeypatch = app
    for bad in ({"limit": 201}, {"limit": 0}, {"state": "replayed"}, {"kind": "x"}):
        assert _call(http, "finance.receipts.list", bad).status_code == 400
    ask = McpAsk(
        invocation["invocation"],
        monkeypatch,
        person("one", extra_scopes=("finance:read",)),
    )
    answer = ask("ask", "finance.receipts.list", {"limit": 1})
    assert answer["ok"] is True, answer
    assert [i["receipt_id"] for i in answer["result"]["items"]] == ["r1"]


def _ids(answer: Any) -> list[str]:
    return [item["receipt_id"] for item in _value(answer)["items"]]


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
def test_a_person_reads_their_own_receipts_to_the_last_page(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    http, engine, _invocation, _mp = app
    monkeypatch.setattr(finance_receipts, "_PAGE", 2)
    assert _ids(_call(http, "finance.receipts.list", {})) == ["r1", "r2"]
    assert [asked["after"] for asked in engine.requests] == [None, "r2", "r4"]
    # The limit counts what the person sees, not what the engine read.
    assert _ids(_call(http, "finance.receipts.list", {"limit": 1})) == ["r1"]


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
def test_only_an_administrator_reads_those_of_everybody_and_it_is_recorded(
    app: Any,
) -> None:
    http, engine, _invocation, _mp = app
    ledger = engine.ledger.entries
    everybody = {"everybody": True}
    refused = _call(http, "finance.receipts.list", everybody)
    assert refused.json()["error"]["code"] == "SCOPE_REQUIRED", refused.text
    assert (engine.requests, ledger) == ([], [])

    signed_in = {"Authorization": f"Bearer {ADMIN}"}
    assert _ids(_call(http, "finance.receipts.list", {}, **signed_in)) == ["r4", "r5"]
    assert ledger == []
    shown = _call(http, "finance.receipts.list", everybody, **signed_in)
    assert _ids(shown) == ["r1", "r2", "r4", "r5"]
    assert [entry["status"] for entry in ledger] == ["reserved", "ok"], ledger

    # An agent of the administrator reads for nobody else.
    asked = len(engine.requests)
    with agent_run():
        kept = _call(http, "finance.receipts.list", everybody, **signed_in)
    assert kept.status_code != 200, kept.text
    assert (len(engine.requests), len(ledger)) == (asked, 2)


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
def test_what_nobody_can_record_is_not_read(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    http, engine, _invocation, _mp = app

    async def full(**_fields: Any) -> Any:
        raise ConnectionError("no entry")

    monkeypatch.setattr(engine.ledger, "audit_append", full)
    signed_in = {"Authorization": f"Bearer {ADMIN}"}
    answer = _call(http, "finance.receipts.list", {"everybody": True}, **signed_in)
    assert answer.status_code != 200, answer.text
    assert engine.requests == []
