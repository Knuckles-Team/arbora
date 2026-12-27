"""Position and paper-trading actions check subject ownership (ARBORA-OPS-R017.2)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.invoke.pipeline_services import EXTERNAL_EFFECT_OPERATIONS
from arbora.api.ops import finance
from arbora.api.registry import Confirm, Effect, Executor, PrincipalRule
from tests.finance import _venue_declared as venue

OPS = {
    op.id: op
    for op in finance.operations()
    if op.id in {"positions.list", "orders.paper_submit"}
}
PAPER = {"account_id": "acct-1", "symbol": "AAPL", "side": "buy", "qty": 2.0}


def _own(account: str = "acct-1") -> Any:
    """What a person sends whose venue has verified ``account`` as theirs."""
    return venue.account_context(account)


def _answered(payload: Any) -> dict[str, Any]:
    """The answer of ``fleet.call``: the whole result of the tool, not only its value."""
    structured = payload if isinstance(payload, dict) else {"result": payload}
    text = [{"type": "text", "text": json.dumps(payload)}]
    return {
        "value": {"content": text, "structuredContent": structured, "isError": False}
    }


def test_the_operations_run_with_the_rights_of_the_person_who_calls() -> None:
    for op in OPS.values():
        assert op.executor is Executor.CALLER
        assert op.principals is PrincipalRule.HUMAN_UNDELEGATED
        assert not op.executor_scopes
    paper = OPS["orders.paper_submit"]
    assert paper.effect is Effect.WRITE and paper.idempotency.name == "KEY_REQUIRED"
    assert paper.confirm is Confirm.PLAN
    assert paper.scopes == {"finance:read", "finance:propose-order"}
    assert "orders.paper_submit" in EXTERNAL_EFFECT_OPERATIONS


@pytest.mark.spec("ARBORA-DATA-MARKET-R003.7")
@pytest.mark.spec("ARBORA-OPS-R017.2")
@pytest.mark.asyncio
async def test_a_paper_order_goes_out_for_the_own_account_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    calls: list[tuple[str, dict[str, Any]]] = []

    async def fleet(_context: Any, op_id: str, arguments: Any, **_k: Any) -> Any:
        assert op_id == "fleet.call"
        calls.append((arguments["tool"], arguments["arguments"]))
        return _answered({"status": "FILLED", "order_id": "o1", "mode": "paper"})

    monkeypatch.setattr(finance, "invoke_registered", fleet)
    paper = OPS["orders.paper_submit"]
    answer = await finance.handle_orders_paper_submit(_own(), PAPER, paper)
    assert answer["value"]["order_id"] == "o1"
    assert calls == [
        (
            "emerald_orders_submit",
            {
                "mode": "paper",
                "symbol": "AAPL",
                "side": "buy",
                "qty": 2.0,
                "order_type": "market",
                "limit_price": 0.0,
            },
        )
    ]
    # Another account, or one the venue has not verified: refused, and nothing is sent.
    for account, code in (("acct-9", "SUBJECT_ACCESS_DENIED"), ("", "UNAVAILABLE")):
        with pytest.raises(OperationRefused) as refused:
            await finance.handle_orders_paper_submit(_own(account), PAPER, paper)
        assert refused.value.code == code
    # A live mode is refused by the handler; it never reaches the venue.
    with pytest.raises(OperationRefused) as refused:
        await finance.handle_orders_paper_submit(
            _own(), {**PAPER, "mode": "live"}, paper
        )
    assert refused.value.code == "POLICY_DENIED" and len(calls) == 1


@pytest.mark.parametrize("op_id", sorted(OPS))
def test_a_request_that_names_an_owner_is_refused(op_id: str) -> None:
    op = OPS[op_id]
    held = PAPER if op_id == "orders.paper_submit" else {"account_id": "acct-1"}
    op.params.model_validate(held)
    with pytest.raises(ValidationError):
        op.params.model_validate({**held, "owner": "bob"})


@pytest.mark.spec("ARBORA-OPS-R017.2")
@pytest.mark.asyncio
async def test_positions_are_read_for_the_own_account_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    asked: list[str] = []

    async def fleet(_context: Any, _op: str, arguments: Any, **_k: Any) -> Any:
        venue.check_call(arguments["tool"], arguments["arguments"])
        asked.append(arguments["tool"])
        return _answered([{"symbol": "AAPL", "qty": 2}])

    monkeypatch.setattr(finance, "invoke_registered", fleet)
    op = OPS["positions.list"]
    answer = await finance.handle_positions_list(_own("a"), {"account_id": "a"}, op)
    assert answer["value"]["items"] == [{"symbol": "AAPL", "qty": 2}]
    with pytest.raises(OperationRefused) as refused:
        await finance.handle_positions_list(_own("a"), {"account_id": "b"}, op)
    assert refused.value.code == "SUBJECT_ACCESS_DENIED"
    assert asked == ["emerald_exchange_get_positions"]


@pytest.mark.spec("ARBORA-OPS-R017.2")
@pytest.mark.asyncio
async def test_an_unanswered_venue_refuses_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    async def fleet(*_a: Any, **_k: Any) -> Any:
        return {"value": {"error": "not in the catalog"}}

    monkeypatch.setattr(finance, "invoke_registered", fleet)
    with pytest.raises(OperationRefused) as refused:
        await finance.handle_positions_list(
            _own("a"), {"account_id": "a"}, OPS["positions.list"]
        )
    assert refused.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R017.2")
@pytest.mark.asyncio
async def test_a_venue_answer_that_does_not_prove_paper_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    async def fleet(_context: Any, _op: str, arguments: Any, **_k: Any) -> Any:
        return {
            "value": json.dumps({"status": "FILLED", "order_id": "o1", "mode": "live"})
        }

    monkeypatch.setattr(finance, "invoke_registered", fleet)
    for answer in ({"mode": "live"}, {}):

        async def reply(
            _c: Any, _o: str, arguments: Any, a: Any = answer, **_k: Any
        ) -> Any:
            return {"value": json.dumps({"order_id": "o1", **a})}

        monkeypatch.setattr(finance, "invoke_registered", reply)
        with pytest.raises(OperationRefused) as refused:
            await finance.handle_orders_paper_submit(
                _own(), PAPER, OPS["orders.paper_submit"]
            )
        assert refused.value.code == "UNAVAILABLE"
        assert "connector_change" in refused.value.details


@pytest.mark.spec("ARBORA-OPS-R017.2")
@pytest.mark.asyncio
async def test_an_unknown_mode_is_refused_before_the_venue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    async def fleet(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the venue was called")

    monkeypatch.setattr(finance, "invoke_registered", fleet)
    for mode in ("sim", "live", ""):
        with pytest.raises(OperationRefused) as refused:
            await finance.handle_orders_paper_submit(
                None, {**PAPER, "mode": mode}, OPS["orders.paper_submit"]
            )
        assert refused.value.code == "POLICY_DENIED"


def test_the_venue_order_tool_requires_the_mode_the_paper_door_sends() -> None:
    """The venue's order tool requires ``mode`` (no default), and the paper door sends it."""
    params, required = venue.SERVED["emerald_orders_submit"]
    assert "mode" in params and "mode" in required
    venue.check_call(
        "emerald_orders_submit",
        {"mode": "paper", "symbol": "AAPL", "side": "buy", "qty": 2.0},
    )


@pytest.mark.spec("ARBORA-DATA-MARKET-R003.16")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entry",
    [
        {},
        {"modes": []},
        {"modes": ["live"]},
        # The tool would never see the mode, so its declaration proves nothing.
        {"modes": ["paper"], "ignore": ["mode"]},
        # A malformed declaration is no declaration.
        {"modes": "paper"},
    ],
)
async def test_no_order_goes_to_a_tool_that_does_not_declare_paper_mode(
    monkeypatch: pytest.MonkeyPatch, entry: dict[str, Any]
) -> None:
    """A connector that ignores the mode would act before its answer is checked."""
    from arbora.api.invoke.pipeline import OperationRefused

    async def fleet(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the venue was called")

    monkeypatch.setattr(finance, "invoke_registered", fleet)
    held = venue.declarations(paper_mode=False)
    submit = {"id": "venue.orders.submit", "tool": "emerald_orders_submit", **entry}
    held.remember(venue.VENUE, {"capabilities": [submit]})
    context = venue.account_context("acct-1", fleet_declarations=held)
    with pytest.raises(OperationRefused) as refused:
        await finance.handle_orders_paper_submit(
            context, PAPER, OPS["orders.paper_submit"]
        )
    assert refused.value.code == "CAPABILITY_UNAVAILABLE"
