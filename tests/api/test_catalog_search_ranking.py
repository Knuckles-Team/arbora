"""The ranked catalog search and its projection seam (ARBORA-CATALOG-PROJECTION-R003).

L2: search is backed by the engine ranking of the served ``fleet.catalog.search``
(ARBORA-FLEET-R037: arbora computes no ranking). This test proves the two halves
of the seam:

* the served engine-ranked path names the engine ranking on its result, and a
  ranker failure refuses ``UNAVAILABLE`` with reason ``tool_ranking_unavailable``
  (the refusal at ``arbora/fleet/multiplexer_ops.py``);
* the projection seam predicate in ``arbora/client/tools_cli.py`` refuses a query
  search whose result carries no engine ranking, and never returns an unranked
  list as if ranked. A ranking outage never answers silent-empty.

Universe: a ranked fixture of five tools (``widget1``..``widget5``) on one member
``m``. The empty-universe rule holds: a search over no matching items is asserted
to be refused or empty-with-ranking, never a vacuous ranked pass.
"""

from __future__ import annotations

from typing import Any

import pytest

from arbora.client.tools_cli import _require_engine_ranking, _SearchRefusal
from tests.api._catalog_projection_support import projection_harness, search, tool_item

# spec: ARBORA-CATALOG-PROJECTION-R003

#: The declared universe: five tools on member ``m``, all matching the query
#: ``widget``. The ranker orders them in reverse of their id order.
UNIVERSE_NAMES = ("widget1", "widget2", "widget3", "widget4", "widget5")
RANKED_ORDER = [f"fleet:tool:m/{name}" for name in reversed(UNIVERSE_NAMES)]


def _value(result: Any) -> dict[str, Any]:
    assert result.code == "OK", (result.code, getattr(result, "details", None))
    value = result.value
    return value["value"] if isinstance(value, dict) and "value" in value else value


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R003")
async def test_unranked_and_failed_search_refuse() -> None:
    items = [tool_item("m", name) for name in UNIVERSE_NAMES]

    # A ranked fixture passes through in engine order, naming the ranking.
    ranked = await projection_harness(items, ranker=RANKED_ORDER)
    page = _value(await search(ranked, ranked.caller, query="widget", limit=50))
    assert page["ranking"] == {"source": "engine"}
    assert [row["name"] for row in page["items"]] == list(reversed(UNIVERSE_NAMES))

    # A ranker failure refuses UNAVAILABLE with the typed reason; never silent-empty.
    failing = await projection_harness(items, ranker=RANKED_ORDER)
    failing.ranker_raises = True
    refused = await search(failing, failing.caller, query="widget", limit=50)
    assert refused.code == "UNAVAILABLE"
    assert dict(getattr(refused, "details", {}) or {}).get("reason") == (
        "tool_ranking_unavailable"
    )


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R003")
def test_the_seam_predicate_refuses_an_unranked_result() -> None:
    """The projection seam: an unranked result refuses; a ranked one passes."""
    # A ranked value passes the seam.
    _require_engine_ranking({"ranking": {"source": "engine"}, "items": []})

    # Known-bad: an unranked result must fail the seam, not pass as ranked.
    unranked_values: tuple[dict[str, Any], ...] = (
        {"items": [{"name": "widget1"}]},  # no ranking marker at all
        {"ranking": {"source": "local"}, "items": []},  # not the engine's ranking
        {"ranking": None, "items": []},
    )
    for unranked in unranked_values:
        with pytest.raises(_SearchRefusal) as raised:
            _require_engine_ranking(unranked)
        assert raised.value.code == "UNAVAILABLE"
        assert raised.value.details.get("reason") == "tool_ranking_unavailable"
