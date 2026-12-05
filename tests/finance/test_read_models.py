"""Market projections keep the provider class key (ARBORA-DATA-MARKET-R009.9)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.domain.finance import read_models
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.finance import MarketsListParams, MarketsSearchParams
from tests.mcp_server._read_port_double import AS_OF, MARKET


def _page(*rows: dict[str, Any]) -> dict[str, Any]:
    return read_models.project_market_page(
        {"as_of": AS_OF, "items": list(rows)}, limit=10, cursor=None
    )


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.9")
def test_market_item_carries_class_key_or_null_and_list_filters_by_it() -> None:
    keyed = _page({**MARKET, "class_key": "weather-2"})["items"][0]
    assert keyed["class_key"] == "weather-2"
    assert _page(MARKET)["items"][0]["class_key"] is None
    assert (
        read_models.project_market({"as_of": AS_OF, "item": MARKET})["item"][
            "class_key"
        ]
        is None
    )
    for bad in ("Weather", "a b", "", "x" * 65):
        with pytest.raises(OperationRefused):
            _page({**MARKET, "class_key": bad})
    assert MarketsListParams(class_key="weather-2").class_key == "weather-2"
    with pytest.raises(ValueError):
        MarketsListParams(class_key="Bad Key")
    with pytest.raises(ValueError):
        MarketsSearchParams.model_validate({"query": "a", "class_key": "weather"})
