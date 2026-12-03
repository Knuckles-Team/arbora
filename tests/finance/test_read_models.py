"""Market items carry a provider class key, or null, and the list filters by it (ARBORA-DATA-MARKET-R009.9)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.domain.finance import read_models
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import finance
from tests.mcp_server._read_port_double import AS_OF, MARKET, FakeReadPort

NO_OP: Any = None


class ClassedPort(FakeReadPort):
    """A provider that keys one market and leaves the other without a key."""

    async def list_markets(self, _c: Any, request: Any) -> Any:
        self.calls.append(("list_markets", request))
        rows = [
            {**MARKET, "market_id": "m-key", "class_key": "prediction-binary"},
            {**MARKET, "market_id": "m-none"},
        ]
        wanted = request.filters.get("class_key")
        if wanted is not None:
            rows = [r for r in rows if r.get("class_key") == wanted]
        return {"as_of": AS_OF, "items": rows}


def _context(port: Any) -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant:one", principal="p"),
        services={"finance_read_port": port},
    )


def _params(**extra: Any) -> dict[str, Any]:
    return {"limit": 50, **extra}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R009.9")
async def test_market_item_carries_class_key_or_null_and_list_filters_by_it() -> None:
    port = ClassedPort()
    everything = await finance.handle_markets_list(_context(port), _params(), NO_OP)
    assert everything["schema_version"] == 1
    keys = {item["market_id"]: item["class_key"] for item in everything["items"]}
    assert keys == {"m-key": "prediction-binary", "m-none": None}
    assert port.calls[0][1].filters == {}

    only = await finance.handle_markets_list(
        _context(port), _params(class_key="prediction-binary"), NO_OP
    )
    assert [i["market_id"] for i in only["items"]] == ["m-key"]
    assert port.calls[1][1].filters == {"class_key": "prediction-binary"}


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.9")
def test_class_key_shape_is_closed_and_the_filter_is_list_only() -> None:
    for good in ("a", "x_1-y", "z" * 64):
        finance.MarketsListParams(class_key=good)
    for bad in ("", "Upper", "has space", "z" * 65, "venue.name"):
        with pytest.raises(ValidationError):
            finance.MarketsListParams(class_key=bad)
    assert "class_key" not in finance.MarketsSearchParams.model_fields
    # A provider value outside the pattern is not passed through.
    with pytest.raises(OperationRefused):
        read_models.project_market_page(
            {"as_of": AS_OF, "items": [{**MARKET, "class_key": "Bad Key"}]},
            limit=5,
            cursor=None,
        )
    # An absent key is null, the envelope version stays 1.
    page = read_models.project_market_page(
        {"as_of": AS_OF, "items": [MARKET]}, limit=5, cursor=None
    )
    assert page["schema_version"] == 1 and page["items"][0]["class_key"] is None
