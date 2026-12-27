"""No path from a recommendation places an order except the proposal door (ARBORA-DATA-MARKET-R007.8).

Every recommendation source and every path to an order is enumerated here. A new path
fails one of the enumerations until it is classified, and classifying it needs the
stage door. No test calls a venue, a brokerage or a host: the venue is a fake at the
fleet-call boundary.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.finance.order_outlet import (
    OrderOutletClosed,
    guard_child_call,
    paper_order_scope,
)
from arbora.api.invoke.pipeline import OperationRefused

#: Test data: the venue connector as a fixture declares it.
VENUE_SERVER = "emerald-exchange"
ORDERS_TOOL = "emerald_orders_submit"
CANCEL_TOOL = "emerald_orders_cancel"
from arbora.api.ops import finance
from arbora.api.ops import fleet as fleet_ops
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet import release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations
from arbora.fleet.gateway_ops import annotation_effect
from tests.api._knowledge_support import NO_OP
from tests.finance._venue_declared import account_context
from tests.finance.test_dca_served import Evaluator, Host, ReceiptMachine, plan

ROOT = Path(__file__).resolve().parents[2] / "arbora"

#: Every module that may name the venue order tool, and why. A new module fails the scan.
VENUE_ORDER_TOOL_MODULES = {
    "api/ops/finance.py": "the paper submit (paper mode only) and the shared venue call",
    "api/domain/finance/order_outlet.py": "the guard admits the declared submit inside the paper door only",
    "api/domain/finance/venue_capabilities.py": "the capability id the two above ask for",
    "core/capability_definitions.py": "defines the capability as money, which the outlet guard reads",
}
#: Every module that sends an engine order-proposal method, and what it may send.
ENGINE_ORDER_METHODS = {
    "api/ops/finance_changes.py": {"FinanceOrderStage", "FinanceOrderPromote"},
    "api/ops/finance_orders.py": {"FinanceOrderReceiptGet"},
}
#: Every served operation that can reach an order, classified. The stage door is the
#: only one that creates an order proposal; the rest place nothing or are paper only.
ORDER_OPERATIONS = {
    "market.order.stage": "the stage door (engine proposal)",
    "market.order.confirm": "the human confirmation that promotes a staged proposal",
    "order.proposal.confirm": "the confirmation receipt of R070",
    "orders.paper_submit": "paper only; a live mode is refused before any call",
    "orders.change": "cancel only; amend and position changes have no venue tool",
    "positions.change": "no venue tool; refuses UNAVAILABLE",
    "wallet.operate": "a signed wallet intent, not an order",
}
#: Every recommendation source and the one thing it may do with an order intent.
RECOMMENDATION_SOURCES = {
    "dca_paper": "paper door (orders.paper_submit), paper mode only",
    "dca_live": "a receipt only; no order call",
    "scan": "an engine signal scan; no order call",
    "engine_recommendation": "no host code places an order from it",
}


def _py_files() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.py") if "__pycache__" not in p.parts)


def _strings_and_names(tree: ast.AST) -> tuple[set[str], set[str]]:
    strings = {
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
    }
    return strings, names


def _scan_modules() -> tuple[set[str], dict[str, set[str]]]:
    """The modules that name the venue order capability, and the engine order methods each sends."""
    named: set[str] = set()
    methods: dict[str, set[str]] = {}
    for path in _py_files():
        strings, names = _strings_and_names(ast.parse(path.read_text(encoding="utf-8")))
        rel = path.relative_to(ROOT).as_posix()
        if "venue.orders.submit" in strings or names & {"ORDERS_SUBMIT"}:
            named.add(rel)
        found = {s for s in strings if s.startswith("FinanceOrder")}
        if found:
            methods[rel] = found
    return named, methods


def _order_reaching_operations() -> set[str]:
    return {
        op.id
        for op in get_registry()
        if any(word in op.id for word in ("order", "position", "wallet"))
        and op.effect is not Effect.READ
    }


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_no_order_path_bypasses_the_stage_door() -> None:
    # 1. Only the classified modules name the venue order tool or send order methods.
    named, methods = _scan_modules()
    assert named == set(VENUE_ORDER_TOOL_MODULES), named ^ set(VENUE_ORDER_TOOL_MODULES)
    assert methods == ENGINE_ORDER_METHODS, methods
    # 2. Every served operation that can reach an order is classified.
    reachable = _order_reaching_operations()
    assert reachable <= set(ORDER_OPERATIONS), reachable - set(ORDER_OPERATIONS)
    # 3. The stage, confirm and paper doors keep their plan confirmation.
    registry = get_registry()
    for door in ("market.order.stage", "market.order.confirm", "orders.paper_submit"):
        op = registry.get(door)
        assert op is not None and op.confirm is Confirm.PLAN, door
    assert set(RECOMMENDATION_SOURCES) == {
        "dca_paper",
        "dca_live",
        "scan",
        "engine_recommendation",
    }


def _context() -> Any:
    """A request context whose fleet holds the admitted venue declaration."""
    return SimpleNamespace(services={"fleet_declarations": _venue()}, caller=None)


def _venue(
    server: str = VENUE_SERVER,
    capabilities: Any = None,
    effects: Any = None,
    admitted: bool = True,
    connector: str = "",
) -> Declarations:
    """An admitted connector's captured declaration, as onboarding stores it."""
    held = Declarations()
    held.remember(
        server,
        {
            "connector": connector,
            "capabilities": (
                [
                    {
                        "id": "venue.orders.submit",
                        "tool": ORDERS_TOOL,
                        "modes": ["paper"],
                    },
                    {"id": "venue.orders.cancel", "tool": CANCEL_TOOL},
                ]
                if capabilities is None
                else capabilities
            ),
        },
    )
    held.remember_tool_effects(server, effects or {ORDERS_TOOL: "irreversible"})
    if admitted:
        held.remember_deployed(server, object())
    return held


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
@pytest.mark.parametrize(
    "server", [VENUE_SERVER, "venue-mcp", "venue-eu-2", "an-unknown-second-venue"]
)
def test_the_outlet_is_closed_by_what_the_tool_is_not_by_its_name(server: str) -> None:
    held = _venue(server=server)
    with pytest.raises(OrderOutletClosed):
        guard_child_call(held, server, ORDERS_TOOL, {"action": "submit"})
    guard_child_call(held, server, CANCEL_TOOL, {"order_id": "o1"})


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_an_undeclared_write_tool_of_a_money_connector_counts_as_money() -> None:
    held = _venue(effects={ORDERS_TOOL: "irreversible", "bulk": "irreversible"})
    with pytest.raises(OrderOutletClosed):
        guard_child_call(held, VENUE_SERVER, "bulk", {"action": "submit"})
    # A tool the pack declares read-only, or a connector with no money capability, is not.
    held = _venue(effects={ORDERS_TOOL: "irreversible", "look": "read_only"})
    guard_child_call(held, VENUE_SERVER, "look", {"action": "submit"})
    reads = _venue(capabilities=[{"id": "venue.guide", "tool": "g"}])
    guard_child_call(reads, VENUE_SERVER, "anything", {"action": "submit"})
    # An unadmitted server's own claim never makes or hides a money tool.
    claims = [{"id": "venue.orders.submit", "tool": "place"}]
    unadmitted = _venue(capabilities=claims, admitted=False)
    guard_child_call(unadmitted, VENUE_SERVER, "place", {"action": "x"})
    hides = [{"id": "venue.guide", "tool": ORDERS_TOOL}]
    with pytest.raises(OrderOutletClosed):
        guard_child_call(
            _venue(capabilities=hides, admitted=False), VENUE_SERVER, ORDERS_TOOL, {}
        )


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_a_tool_is_money_by_any_of_its_capabilities_and_by_an_unknown_one() -> None:
    held = _venue(
        capabilities=[
            {"id": "payment.send", "tool": "pay"},
            {"id": "finance", "tool": "pay"},
            {"id": "brand.new", "tool": "new"},
            {"id": "venue.portfolio", "tool": "positions"},
            {"id": "finance", "tool": "positions"},
        ]
    )
    for tool in ("pay", "new"):
        with pytest.raises(OrderOutletClosed) as refused, paper_order_scope():
            guard_child_call(held, VENUE_SERVER, tool, {})
        assert "places no orders" in refused.value.details["reason"]
    guard_child_call(held, VENUE_SERVER, "positions", {})


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_the_stop_for_orders_passes_while_orders_are_refused() -> None:
    """``fleet.call`` lets the brake through; an order and the restart do not pass."""
    held = _venue(
        capabilities=[
            {"id": "venue.orders.submit", "tool": ORDERS_TOOL},
            {"id": "venue.trading.halt", "tool": "halt"},
            {"id": "venue.trading.resume", "tool": "resume"},
        ],
        effects={ORDERS_TOOL: "irreversible", "halt": "irreversible"},
    )
    context = SimpleNamespace(services={"tool_declarations": held})

    def call(tool: str) -> None:
        params = {"server": VENUE_SERVER, "tool": tool, "arguments": {}}
        fleet_ops._guard_money_call(context, params)

    for tool in (ORDERS_TOOL, "resume"):
        with pytest.raises(OrderOutletClosed):
            call(tool)
    call("halt")


#: What the emerald-exchange releases without a declaration serve besides its reads: the tool, its ``destructiveHint``
#: and whether it moves money. Its ``connector://resources`` names no capability.
RELEASED = {
    "emerald_debate_record_round": (False, False),
    "emerald_debate_risk_veto": (False, False),
    "emerald_debate_start": (False, False),
    "emerald_debate_submit_argument": (False, False),
    "emerald_exchange_exchanges": (False, False),
    # 2.2.0 and 2.3.1 serve the methods of the exchange, 1.0.1 without "exchange".
    "emerald_exchange_cancel_order": (False, False),
    "emerald_exchange_merge_positions": (False, True),
    "emerald_exchange_submit_order": (False, True),
    "emerald_cancel_order": (None, False),
    "emerald_merge_positions": (None, True),
    "emerald_submit_order": (None, True),
    "emerald_ingest_snapshot": (None, False),
    "emerald_journal_record_geopolitical_risk": (False, False),
    "emerald_journal_record_sentiment": (False, False),
    "emerald_journal_record_strategy_card": (False, False),
    "emerald_orders_cancel": (True, False),
    "emerald_orders_halt": (True, False),
    "emerald_orders_resume": (False, True),
    "emerald_orders_submit": (False, True),
    "emerald_payments_halt": (True, False),
    "emerald_payments_send": (True, True),
    "emerald_strategy_promote": (False, True),
    "emerald_x402_pay": (False, True),
    "emerald_xrpl_amm_swap": (True, True),
    "emerald_xrpl_escrow_create": (True, True),
    "emerald_xrpl_escrow_refuse": (True, True),
    "emerald_xrpl_escrow_release": (True, True),
    "emerald_xrpl_halt": (True, False),
    "emerald_xrpl_offer_cancel": (True, False),
    "emerald_xrpl_offer_create": (True, True),
    "emerald_xrpl_send_rlusd": (True, True),
    "emerald_xrpl_send_xrp": (True, True),
    "emerald_xrpl_sign": (True, True),
    "emerald_xrpl_trust_raise": (True, True),
    "emerald_xrpl_trust_remove": (True, True),
    "emerald_xrpl_trust_set": (True, True),
    "emerald_xrpl_wallet_create": (True, False),
    "wallet_operation_apply": (None, True),
}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
@pytest.mark.parametrize(
    ("server", "connector", "admitted"),
    [
        (VENUE_SERVER, "emerald-exchange-mcp", True),
        ("my-venue", "another-connector", False),
        (VENUE_SERVER, "", False),
    ],
)
@pytest.mark.parametrize("tool", sorted(RELEASED))
async def test_a_release_without_declarations_moves_no_money(
    tool: str, server: str, connector: str, admitted: bool
) -> None:
    """The whole ``fleet.call`` handler, with what the published release declares."""
    hint, money = RELEASED[tool]
    held = _venue(server, [], {"other": "read_only"}, admitted, connector)
    sent: list[str] = []

    async def call(_caller: Any, _server: str, name: str, *_: Any, **__: Any) -> Any:
        sent.append(name)
        return {}

    context = SimpleNamespace(
        services={
            "fleet_gateway": SimpleNamespace(call=call),
            "tool_declarations": held,
        }
    )
    params = {"server": server, "tool": tool, "arguments": {}}
    if money:
        with pytest.raises(OperationRefused) as refused:
            await fleet_ops.handle_fleet_call(context, params, None)  # type: ignore[arg-type]
        assert refused.value.code == "ORDER_OUTLET_CLOSED" and not sent
    else:
        fleet_ops._guard_money_call(context, params)
    effect = annotation_effect({} if hint is None else {"destructiveHint": hint})[0]
    asks = AskedCalls(lambda _: "", held).built_in(server, tool, effect)
    assert asks is (hint is not False and not money)


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
@pytest.mark.parametrize(
    ("server", "tool"),
    [
        # Published as a read, as a plain write and as destructive.
        (
            "craft-suite-api",
            "craft_suite_stripe_create_checkout_session_json_handler",
        ),
        (
            "craft-suite-api",
            "craft_suite_moderator_add_banked_balance_to_wallet_handler",
        ),
        ("erpnext-agent", "erpnext_submit_salary_slips"),
        ("erpnext-agent", "erpnext_create_payroll_entry"),
        ("erpnext-agent", "erpnext_assign_salary_structure"),
        ("erpnext-agent", "erpnext_create_bank_account"),
        ("erpnext-agent", "erpnext_create_salary_slips"),
        ("postiz-agent", "postiz_reset_credits"),
        ("erpnext-agent", "erpnext_call_method"),
        ("erpnext-agent", "erpnext_run_document_method"),
    ],
)
@pytest.mark.parametrize("effect", [Effect.READ, Effect.WRITE, Effect.DESTRUCTIVE])
def test_a_released_money_tool_asks_one_person_each_time(
    server: str, tool: str, effect: Effect
) -> None:
    held = _venue(server, capabilities=[], connector=server)
    calls = AskedCalls(lambda _: "", held)
    declared = (effect, Confirm.NONE, PrincipalRule.ANY)
    if effect is Effect.DESTRUCTIVE:
        declared = (effect, Confirm.PLAN, PrincipalRule.ANY)
    judged = calls.judged(server, tool, declared)
    assert judged == (Effect.DESTRUCTIVE, Confirm.PLAN, PrincipalRule.ANY)
    assert calls.built_in(server, tool, judged[0], {})
    guard_child_call(held, server, tool, {})


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_a_released_tool_with_actions_is_money_unless_the_action_places_nothing() -> (
    None
):
    held = _venue(capabilities=[])
    guard_child_call(held, VENUE_SERVER, "emerald_orders", {"action": "halt"})
    for arguments in ({"action": "submit"}, {"action": ["halt"]}, {}, None):
        with pytest.raises(OrderOutletClosed):
            guard_child_call(held, VENUE_SERVER, "emerald_orders", arguments)


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
@pytest.mark.parametrize("action", ["status", "cancel", "halt"])
def test_a_stop_of_a_released_order_tool_waits_for_nobody(
    action: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _venue("venue", capabilities=[], effects={"emerald_orders": "irreversible"})
    held._evidence["venue"] = "evidence"
    monkeypatch.setattr(release_proof, "proven_evidence", lambda _server: "evidence")
    calls = AskedCalls(lambda _: "", held)
    declared = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)
    given = {"action": action}
    assert calls.judged("venue", "emerald_orders", declared, given) == declared
    # The table excuses the name of the tool, not what else the call asks for.
    more = {**given, "command": "purchase"}
    assert calls.judged("venue", "emerald_orders", declared, more) != declared


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize(
    "tool",
    [
        "Emerald-Orders-Submit",
        "emerald-exchange-mcp__emerald_orders_submit",
        "venue.emerald_submit_order",
    ],
)
def test_a_released_payment_tool_is_known_however_its_name_is_written(
    tool: str, declared: bool
) -> None:
    capabilities = [{"tool": tool, "id": "messaging.post.mattermost"}] * declared
    held = _venue("another-server", capabilities)
    with pytest.raises(OrderOutletClosed):
        guard_child_call(held, "another-server", tool, {})


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_the_paper_door_scope_admits_a_submit_on_a_renamed_server() -> None:
    held = _venue(server="venue-mcp")
    with paper_order_scope():
        guard_child_call(held, "venue-mcp", ORDERS_TOOL, {"action": "submit"})


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_the_venue_order_tool_admits_only_a_cancel_and_the_paper_door() -> None:
    held = _venue()
    # A cancel is its own declared capability; it places nothing.
    guard_child_call(held, VENUE_SERVER, CANCEL_TOOL, {"order_id": "o1"})
    # The submit is closed whatever arguments it carries, outside the paper door.
    for arguments in ({"action": "cancel"}, {"symbol": "X"}, {}, None):
        with pytest.raises(OrderOutletClosed):
            guard_child_call(held, VENUE_SERVER, ORDERS_TOOL, arguments)
    with paper_order_scope():
        guard_child_call(held, VENUE_SERVER, ORDERS_TOOL, {"symbol": "X"})
        # The scope admits the declared submit only, not another money tool.
        other = _venue(effects={ORDERS_TOOL: "irreversible", "bulk": "irreversible"})
        with pytest.raises(OrderOutletClosed):
            guard_child_call(other, VENUE_SERVER, "bulk", {})
    # Another venue tool or another server is not the order tool.
    guard_child_call(
        _venue(effects={ORDERS_TOOL: "irreversible", "venue_guide": "read_only"}),
        VENUE_SERVER,
        "venue_guide",
        {"action": "submit"},
    )
    guard_child_call(_venue(), "unadmitted", "place", {"action": "submit"})


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
async def test_a_direct_fleet_call_cannot_place_an_order() -> None:
    gateway_calls: list[Any] = []
    context = SimpleNamespace(
        services={
            "fleet_gateway": SimpleNamespace(call=gateway_calls.append),
            "tool_declarations": _venue(),
        }
    )
    for arguments in ({}, {"action": "place"}, {"symbol": "X", "qty": 1}):
        params = {"server": VENUE_SERVER, "tool": ORDERS_TOOL, "arguments": arguments}
        with pytest.raises(OperationRefused) as refused:
            await fleet_ops.handle_fleet_call(context, params, None)  # type: ignore[arg-type]
        assert refused.value.code == "ORDER_OUTLET_CLOSED"
    assert gateway_calls == []


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
async def test_the_paper_door_is_paper_only_and_the_only_submit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    venue: list[dict[str, Any]] = []

    async def fleet_call(context: Any, op_id: str, params: dict[str, Any]) -> Any:
        # The real fleet.call applies the same guard before the child is reached.
        guard_child_call(
            _venue(), params["server"], params["tool"], params["arguments"]
        )
        venue.append(params["arguments"])
        return {"value": {"order_id": "paper-1", "mode": "paper"}}

    monkeypatch.setattr(finance, "invoke_registered", fleet_call)
    params = {"account_id": "a1", "symbol": "X", "side": "buy", "qty": 1}
    context = account_context("a1", fleet_declarations=_venue())
    with pytest.raises(OperationRefused) as live:
        await finance.handle_orders_paper_submit(
            context, {**params, "mode": "live"}, NO_OP
        )
    assert live.value.code == "POLICY_DENIED" and venue == []
    done = await finance.handle_orders_paper_submit(context, params, NO_OP)
    assert done["value"]["order_id"] == "paper-1"
    assert [a["symbol"] for a in venue] == ["X"]
    # Outside the paper door the same venue call is refused.
    with pytest.raises(OrderOutletClosed):
        await fleet_call(
            None,
            "fleet.call",
            {
                "server": VENUE_SERVER,
                "tool": ORDERS_TOOL,
                "arguments": {"action": "submit"},
            },
        )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
async def test_every_recommendation_source_stops_at_a_proposal() -> None:
    from arbora.api.domain.finance.dca import run_dca_due

    machine, evaluator, host = ReceiptMachine(), Evaluator(), Host()
    # A live DCA occurrence is a receipt: the host's paper door is never called.
    await run_dca_due(
        machine.engine(), evaluator.send, host, plan(mode="live"), "p1:live-1"
    )
    assert host.paper == []
    # A paper occurrence reaches only the paper door.
    await run_dca_due(machine.engine(), evaluator.send, host, plan(), "p1:paper-1")
    assert len(host.paper) == 1
    # The loop body's job kinds are known; none but the paper door places anything.
    from arbora.finance import loop_body

    source = Path(loop_body.__file__).read_text(encoding="utf-8")
    assert ORDERS_TOOL not in source and "market.order" not in source
