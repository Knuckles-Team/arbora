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

_READS = {
    "venue.markets.list": "emerald_exchange_list_markets",
    "venue.markets.search": "emerald_exchange_search_markets",
    "venue.markets.get": "emerald_exchange_get_market",
    "venue.events.list": "emerald_exchange_list_events",
    "venue.events.search": "emerald_exchange_search_events",
    "venue.events.get": "emerald_exchange_get_event",
    "venue.orders.list": "emerald_exchange_list_orders",
    "venue.orders.search": "emerald_exchange_search_orders",
    "venue.orders.get": "emerald_exchange_get_order",
    "venue.ledger.list": "emerald_exchange_list_ledger",
}
_TOOLS = {
    "venue.account.binding": "emerald_exchange_account_binding",
    "venue.orders": "emerald_orders",
    "venue.portfolio": "emerald_portfolio",
    "venue.strategy": "emerald_strategy",
    "venue.market_data": "emerald_market_data",
    "venue.corporate_actions": "emerald_exchange_corporate_actions",
    "venue.forecast_sample": "emerald_forecast_sample",
}
CAPABILITIES: list[dict[str, Any]] = [
    *({"id": cap, "tool": tool} for cap, tool in {**_READS, **_TOOLS}.items()),
    {"id": "venue.guide", "uri": GUIDE_URI},
]


def declarations() -> Declarations:
    """The captured, admitted declaration of the venue connector."""
    held = Declarations()
    held.remember(VENUE, {"capabilities": CAPABILITIES})
    held.remember_deployed(VENUE, DeployedPack(1, "a" * 64, {}))
    return held


def context(caller: Any = None, **extra: Any) -> Any:
    """A request context whose fleet holds the admitted venue declaration."""
    from types import SimpleNamespace

    return SimpleNamespace(
        services={"fleet_declarations": declarations(), **extra}, caller=caller
    )
