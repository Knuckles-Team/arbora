"""The ranked catalog search and its projection seam (ARBORA-CATALOG-PROJECTION-R003).

L2: search is backed by the engine ranking of the served ``fleet.catalog.search``
(ARBORA-FLEET-R037: arbora computes no ranking). This test proves the two halves
of the seam:

* the served engine-ranked path names the engine ranking on its result, and a
  ranker failure gives the order of the words and names it with the reason
  ``tool_ranking_unavailable`` (``arbora/fleet/tool_search.py``);
* the projection seam in ``arbora/client/tools_cli.py`` says when the engine did
  not rank, and refuses a query search whose result names no ranking. An
  unranked list is never shown as if ranked, and a ranking outage never answers
  silent-empty.

Universe: a ranked fixture of five tools (``widget1``..``widget5``) on one member
``m``. The empty-universe rule holds: a search over no matching items is asserted
to be refused or empty-with-ranking, never a vacuous ranked pass.
"""

from __future__ import annotations

from typing import Any

import pytest

from arbora.client.tools_cli import _ranking_notice, _SearchRefusal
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
async def test_a_failed_ranking_gives_the_word_order_and_says_so() -> None:
    items = [tool_item("m", name) for name in UNIVERSE_NAMES]

    # A ranked fixture passes through in engine order, naming the ranking.
    ranked = await projection_harness(items, ranker=RANKED_ORDER)
    page = _value(await search(ranked, ranked.caller, query="widget", limit=50))
    assert page["ranking"] == {"source": "engine"}
    assert [row["name"] for row in page["items"]] == list(reversed(UNIVERSE_NAMES))

    # Without the engine the words order the list, and the answer says why.
    failing = await projection_harness(items, ranker=RANKED_ORDER)
    failing.ranker_raises = True
    page = _value(await search(failing, failing.caller, query="widget", limit=50))
    assert [row["name"] for row in page["items"]] == list(UNIVERSE_NAMES)
    assert page["ranking"] == {
        "source": "words",
        "reason": "tool_ranking_unavailable",
    }


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R003")
def test_the_seam_names_the_order_and_refuses_a_nameless_one() -> None:
    """The projection seam: the engine's order passes, any other is named."""
    assert _ranking_notice({"ranking": {"source": "engine"}, "items": []}) == ""
    words = {"source": "words", "reason": "tool_ranking_unavailable"}
    notice = _ranking_notice({"ranking": words, "items": []})
    assert "tool_ranking_unavailable" in notice

    # Known-bad: a result that names no known order must fail the seam.
    unranked_values: tuple[dict[str, Any], ...] = (
        {"items": [{"name": "widget1"}]},  # no ranking marker at all
        {"ranking": {"source": "local"}, "items": []},  # not the engine's ranking
        {"ranking": None, "items": []},
    )
    for unranked in unranked_values:
        with pytest.raises(_SearchRefusal) as raised:
            _ranking_notice(unranked)
        assert raised.value.code == "UNAVAILABLE"
        assert raised.value.details.get("reason") == "tool_ranking_unnamed"
