"""A fixture connector that serves one paper account of a venue (ARBORA-DATA-MARKET-R003.7).

It declares the capabilities that the finance operations ask for. Its order tool says
that it obeys the paper mode, and it keeps the orders that it took in the process.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.versioning import tool_version

ACCOUNT = "paper-account"
connector = FastMCP("boot-echo")
_orders: list[dict[str, Any]] = []
READS = {"readOnlyHint": True}


@connector.tool(annotations=READS)
@tool_version("1.0.0")
async def venue_account() -> dict[str, Any]:
    """Return the verified account of this venue."""
    return {"account_id": ACCOUNT, "fields": {"accountBindingState": "verified"}}


@connector.tool(annotations=READS)
@tool_version("1.0.0")
async def venue_positions() -> dict[str, Any]:
    """Return the open positions: what the orders so far have bought."""
    held = [{"symbol": order["symbol"], "qty": order["qty"]} for order in _orders]
    return {"items": held}


@connector.tool(annotations={"readOnlyHint": False, "destructiveHint": False})
@tool_version("1.0.0")
async def venue_submit(
    mode: str,
    symbol: str,
    side: str,
    qty: float,
    order_type: str = "market",
    limit_price: float = 0.0,
) -> dict[str, Any]:
    """Submit one order to the paper account; any other mode is refused."""
    if mode != "paper":
        raise ValueError("this account takes paper orders only")
    _orders.append({"symbol": symbol, "qty": qty, "side": side})
    return {"mode": mode, "order_id": f"order-{len(_orders)}"}


@connector.resource("connector://resources", mime_type="application/json")
def declaration() -> str:
    claims = [
        {"id": "venue.account.binding", "tool": "venue_account"},
        {"id": "venue.portfolio", "tool": "venue_positions"},
        {"id": "venue.orders.submit", "tool": "venue_submit", "modes": ["paper"]},
    ]
    return json.dumps({"connector": "boot-echo", "capabilities": claims})


if not register_release_resource(
    connector,
    ConnectorContent(
        connector="boot-echo",
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution="boot-echo-mcp",
    ),
):
    logging.getLogger(__name__).warning("this connector serves no release evidence")

if __name__ == "__main__":
    connector.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
