"""What the venue connector declares at ``connector://resources`` (test data).

Finance code names no connector: it asks for a capability and the declaration
answers (ARBORA-FLEET-R121). A venue connector must add exactly these entries.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.fleet.declarations import Declarations

VENUE = "emerald-exchange"

#: The connector's own claims and served tools, recorded by
#: ``scripts/record_connector_surface.py``; never edited by hand
#: (``test_venue_recording.py`` fails on an edit).
RECORDING: dict[str, Any] = json.loads(
    (Path(__file__).parent / "venue_recording.json").read_text(encoding="utf-8")
)
CAPABILITIES: list[dict[str, Any]] = RECORDING["capabilities"]
GUIDE_URI: str = next(c["uri"] for c in CAPABILITIES if c["id"] == "venue.guide")

#: Tool -> (parameters, required) as the connector's built server lists them.
SERVED: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    tool: (frozenset(shape["params"]), frozenset(shape["required"]))
    for tool, shape in RECORDING["served"].items()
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


def with_paper_mode(entry: dict[str, Any]) -> dict[str, Any]:
    """The recorded entry with the order modes the connector still has to declare."""
    if entry["id"] != "venue.orders.submit":
        return entry
    return {**entry, "modes": ["paper"]}


def _entries(paper_mode: bool) -> list[dict[str, Any]]:
    return [with_paper_mode(e) for e in CAPABILITIES] if paper_mode else CAPABILITIES


def declarations(*, paper_mode: bool = True) -> Declarations:
    """The captured, admitted declaration of the venue connector."""
    held = Declarations()
    held.remember(VENUE, {"capabilities": _entries(paper_mode)})
    held.remember_deployed(VENUE, DeployedPack(1, "a" * 64, {}))
    held.remember(FIXTURE, {"capabilities": FIXTURE_CAPABILITIES})
    held.remember_deployed(FIXTURE, DeployedPack(1, "b" * 64, {}))
    return held


def account_context(account: str, **extra: Any) -> Any:
    """The same for a signed-in person whose venue has verified ``account``."""
    from types import SimpleNamespace

    async def verified(_context: Any, _tenant: str) -> str:
        return account

    port = SimpleNamespace(account_binding=verified)
    caller = SimpleNamespace(tenant="t1", principal="alice")
    return context(caller, **{"finance_read_port": port, **extra})


def context(caller: Any = None, **extra: Any) -> Any:
    """A request context whose fleet holds the admitted venue declaration."""
    from types import SimpleNamespace

    return SimpleNamespace(
        services={"fleet_declarations": declarations(), **extra}, caller=caller
    )
