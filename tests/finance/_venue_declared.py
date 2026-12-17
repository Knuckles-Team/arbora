"""What the venue connector declares at ``connector://resources`` (test data).

Finance code names no connector: it asks for a capability and the declaration
answers (ARBORA-FLEET-R121). A venue connector must add exactly these entries.
"""

from __future__ import annotations

from typing import Any

from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.fleet.declarations import Declarations

VENUE = "emerald-exchange"
GUIDE_URI = "skill://emerald-exchange-leveraged-trading/SKILL.md"

#: The claims the venue connector declares today, with the parameters its served
#: tools take (``SERVED``); a capability it does not serve is simply absent.
_IGNORED = ["account", "position", "snapshot"]
CAPABILITIES: list[dict[str, Any]] = [
    {"id": "venue.account.binding", "tool": "emerald_exchange_get_account_snapshot"},
    {"id": "venue.orders.submit", "tool": "emerald_orders_submit"},
    {"id": "venue.orders.cancel", "tool": "emerald_orders_cancel"},
    {"id": "venue.portfolio", "tool": "emerald_exchange_get_positions"},
    {"id": "venue.market_data", "tool": "emerald_exchange_get_quote"},
    {
        "id": "venue.markets.list",
        "tool": "emerald_exchange_list_markets",
        "arguments": {"position": "cursor"},
        "ignore": ["account", "snapshot"],
    },
    {
        "id": "venue.markets.search",
        "tool": "emerald_exchange_search_markets",
        "ignore": _IGNORED,
    },
    {
        "id": "venue.markets.get",
        "tool": "emerald_exchange_get_market",
        "arguments": {"resource_id": "market_id"},
        "ignore": [*_IGNORED, "limit"],
    },
    {
        "id": "venue.events.list",
        "tool": "emerald_exchange_list_events",
        "arguments": {"position": "cursor"},
        "ignore": ["account", "snapshot"],
    },
    {
        "id": "venue.events.search",
        "tool": "emerald_exchange_search_events",
        "ignore": _IGNORED,
    },
    {
        "id": "venue.events.get",
        "tool": "emerald_exchange_get_event",
        "arguments": {"resource_id": "event_id"},
        "ignore": [*_IGNORED, "limit"],
    },
    {
        "id": "venue.orders.list",
        "tool": "emerald_exchange_list_orders",
        "ignore": _IGNORED,
    },
    {
        "id": "venue.orders.search",
        "tool": "emerald_exchange_search_orders",
        "ignore": _IGNORED,
    },
    {
        "id": "venue.orders.get",
        "tool": "emerald_exchange_get_order",
        "arguments": {"resource_id": "order_id"},
        "ignore": _IGNORED,
    },
    {
        "id": "venue.ledger.list",
        "tool": "emerald_payments_list_payments",
        "ignore": [*_IGNORED, "query"],
    },
    {"id": "venue.guide", "uri": GUIDE_URI},
]

#: Tool -> (parameters, required) as the connector's live tool list serves them.
SERVED: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "emerald_exchange_get_account_snapshot": (frozenset(), frozenset()),
    "emerald_exchange_get_positions": (frozenset(), frozenset()),
    "emerald_exchange_get_quote": (frozenset({"symbol"}), frozenset({"symbol"})),
    "emerald_exchange_list_orders": (frozenset({"status", "limit"}), frozenset()),
    "emerald_exchange_search_orders": (
        frozenset({"query", "status", "limit"}),
        frozenset({"query"}),
    ),
    "emerald_exchange_get_order": (frozenset({"order_id"}), frozenset({"order_id"})),
    "emerald_payments_list_payments": (frozenset({"limit"}), frozenset()),
    "emerald_exchange_list_markets": (
        frozenset({"venue", "status", "limit", "cursor", "event_id"}),
        frozenset(),
    ),
    "emerald_exchange_search_markets": (
        frozenset({"query", "venue", "status", "limit"}),
        frozenset({"query"}),
    ),
    "emerald_exchange_get_market": (
        frozenset({"market_id", "venue"}),
        frozenset({"market_id"}),
    ),
    "emerald_exchange_list_events": (
        frozenset({"venue", "status", "limit", "cursor"}),
        frozenset(),
    ),
    "emerald_exchange_search_events": (
        frozenset({"query", "venue", "status", "limit"}),
        frozenset({"query"}),
    ),
    "emerald_exchange_get_event": (
        frozenset({"event_id", "venue"}),
        frozenset({"event_id"}),
    ),
    "emerald_orders_submit": (
        frozenset(
            {
                "symbol",
                "side",
                "qty",
                "order_type",
                "limit_price",
                "order_id",
                "mode",
                "confirmation",
            }
        ),
        frozenset(),
    ),
    "emerald_orders_cancel": (
        frozenset(
            {
                "symbol",
                "side",
                "qty",
                "order_type",
                "limit_price",
                "order_id",
                "mode",
                "confirmation",
            }
        ),
        frozenset(),
    ),
}


def check_call(tool: str, arguments: dict[str, Any]) -> None:
    """Fail unless the live tool list serves ``tool`` and accepts exactly these arguments."""
    assert tool in SERVED, f"{tool} is not served"
    params, required = SERVED[tool]
    assert set(arguments) <= params, f"{tool} does not take {set(arguments) - params}"
    assert required <= set(arguments), f"{tool} needs {required - set(arguments)}"


#: A provider of the functions the venue connector does not serve yet (a strategy
#: recommendation, a forecast sample, corporate actions): a fixture so
#: arbora's handling of them stays covered; it is not any real connector.
FIXTURE = "fixture-venue-extras-mcp"
FIXTURE_CAPABILITIES: list[dict[str, Any]] = [
    {"id": "venue.strategy", "tool": "fixture_strategy"},
    {"id": "venue.forecast_sample", "tool": "fixture_forecast_sample"},
    {"id": "venue.corporate_actions", "tool": "fixture_corporate_actions"},
]


def declarations() -> Declarations:
    """The captured, admitted declaration of the venue connector."""
    held = Declarations()
    held.remember(VENUE, {"capabilities": CAPABILITIES})
    held.remember_deployed(VENUE, DeployedPack(1, "a" * 64, {}))
    held.remember(FIXTURE, {"capabilities": FIXTURE_CAPABILITIES})
    held.remember_deployed(FIXTURE, DeployedPack(1, "b" * 64, {}))
    return held


def context(caller: Any = None, **extra: Any) -> Any:
    """A request context whose fleet holds the admitted venue declaration."""
    from types import SimpleNamespace

    return SimpleNamespace(
        services={"fleet_declarations": declarations(), **extra}, caller=caller
    )
