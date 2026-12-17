"""The capabilities the finance operations ask the fleet for (ARBORA-FLEET-R121).

Finance code names no connector. The connector that serves a person's venue
declares each capability below at ``connector://resources``, naming its own tool
and mapping the core argument names; none declared is the typed
``CAPABILITY_UNAVAILABLE`` answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = [
    "ACCOUNT_BINDING",
    "CORPORATE_ACTIONS",
    "FORECAST_SAMPLE",
    "GUIDE",
    "MARKET_DATA",
    "ORDERS_CANCEL",
    "ORDERS_SUBMIT",
    "PORTFOLIO",
    "READS",
    "STRATEGY",
]

ACCOUNT_BINDING = "venue.account.binding"
ORDERS_SUBMIT = "venue.orders.submit"
ORDERS_CANCEL = "venue.orders.cancel"
PORTFOLIO = "venue.portfolio"
STRATEGY = "venue.strategy"
MARKET_DATA = "venue.market_data"
CORPORATE_ACTIONS = "venue.corporate_actions"
FORECAST_SAMPLE = "venue.forecast_sample"
#: The finance guide, a skill resource: the declaration names its ``uri``.
GUIDE = "venue.guide"

#: One typed read of the port, and the capability that serves it.
READS: Mapping[str, str] = MappingProxyType(
    {
        "list_markets": "venue.markets.list",
        "search_markets": "venue.markets.search",
        "get_market": "venue.markets.get",
        "list_events": "venue.events.list",
        "search_events": "venue.events.search",
        "get_event": "venue.events.get",
        "list_orders": "venue.orders.list",
        "search_orders": "venue.orders.search",
        "get_order": "venue.orders.get",
        "list_ledger": "venue.ledger.list",
    }
)
