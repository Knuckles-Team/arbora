"""The order of one catalog search (ARBORA-OPS-R866, ARBORA-FLEET-R037).

The engine chooses the tools: it is asked over every tool that this person may use and
that the filters of the search leave, and answers the best of them. Its choice comes
first, then the other items that mention a word of the query. An installation holds tens
of thousands of tools, so the page is cut after the order, never before it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain, zip_longest
from typing import TYPE_CHECKING, Any

from arbora.api.domain.fleet.ranking import (
    RankCandidate,
    Ranked,
    RankingPort,
    floor_order,
)

if TYPE_CHECKING:
    from arbora.fleet.catalog_items import CatalogItem

logger = logging.getLogger(__name__)

#: ``rank(servers, tools)`` answers the engine's best tools as catalog item ids, best
#: first, over every tool of ``servers`` and the single ``tools`` beside them.
AskTools = Callable[[Sequence[str], Sequence[str]], Awaitable[Sequence[str]]]

#: The most single tools one question names (the engine's bound on a request).
MAX_SINGLE_TOOLS = 4096


@dataclass(slots=True)
class Usable:
    """What one person may use within the filters of one search."""

    items: dict[str, CatalogItem] = field(default_factory=dict)
    #: The servers of which the rights or the filters leave out a tool.
    partly: set[str] = field(default_factory=set)

    def tools(self) -> dict[str, CatalogItem]:
        return {i: item for i, item in self.items.items() if _is_tool(item)}


def question_scope(
    tools: Mapping[str, CatalogItem], partly: Iterable[str]
) -> tuple[list[str], list[str]]:
    """The servers and the single tools that a question names.

    A server of which every tool may be used is named itself. Of any other the tools
    are named one by one, as long as one request holds them; a larger one is named
    itself, and what the person may not use leaves the answer (:func:`arranged`).
    """
    by_server: dict[str, list[str]] = {}
    for item_id, item in tools.items():
        by_server.setdefault(str(item.server), []).append(item_id)
    single: list[str] = []
    named_in_part = set(partly)
    whole = [name for name in by_server if name not in named_in_part]
    parts = [name for name in by_server if name in named_in_part]
    for name in sorted(parts, key=lambda name: (len(by_server[name]), name)):
        if len(single) + len(by_server[name]) > MAX_SINGLE_TOOLS:
            whole.append(name)
        else:
            single.extend(by_server[name])
    return sorted(whole), sorted(single)


async def port_order(
    port: RankingPort, query: str, items: Iterable[CatalogItem]
) -> Ranked:
    """The items in the order of the host's ranking port."""
    candidates = _candidates(items)
    if not candidates:
        return Ranked([], "medulla")
    question = "catalog.catalog_item_rank"
    sourced = getattr(port, "aordered", None)
    if sourced is not None:
        answer: Ranked = await sourced(question, query, candidates)
        return answer
    arank = getattr(port, "arank", None)
    if arank is not None:
        return Ranked(await arank(question, query, candidates), "medulla")
    return Ranked(port.rank(question, query, candidates), "medulla")


def _candidates(items: Iterable[CatalogItem]) -> list[RankCandidate]:
    return [
        RankCandidate(
            item.id,
            item.name,
            f"{item.description} {item.server or ''}".strip(),
            "catalog_item",
        )
        for item in sorted(items, key=lambda item: item.id)
    ]


def _by_words(reason: str) -> dict[str, Any]:
    return {"source": "words", "reason": reason}


def _named(ranked: Ranked) -> dict[str, Any]:
    if ranked.source == "medulla":
        return {"source": "engine"}
    return _by_words(ranked.reason)


async def _chosen(ask: AskTools, usable: Usable) -> tuple[list[str], str]:
    """The engine's choice among the usable tools, or why there is none."""
    tools = usable.tools()
    try:
        answer = await ask(*question_scope(tools, usable.partly))
    except Exception:
        logger.warning("the engine ranked no tools", exc_info=True)
        return [], "tool_ranking_unavailable"
    # The rights and the filters are checked once more, on every tool of the answer.
    chosen = [item_id for item_id in dict.fromkeys(answer) if item_id in tools]
    return chosen, "" if chosen else "no_tool_ranked"


def _is_tool(item: CatalogItem) -> bool:
    return item.kind == "tool"


async def _ordered_by_words(
    matched: Mapping[str, CatalogItem], query: str, port: RankingPort, reason: str
) -> tuple[list[CatalogItem], dict[str, Any]]:
    """What mentions a word, in the port's order; ``reason`` says why no tool was chosen."""
    ranked = await port_order(port, query, matched.values())
    items = [matched[i] for i in ranked.order]
    return items, _by_words(reason) if reason else _named(ranked)


async def _behind(
    chosen: list[str],
    usable: Usable,
    matched: Mapping[str, CatalogItem],
    query: str,
    port: RankingPort,
) -> tuple[list[CatalogItem], dict[str, Any]]:
    """The engine's choice and what follows it."""
    others = [item for item in matched.values() if not _is_tool(item)]
    beside = await port_order(port, query, others)
    ranking: dict[str, Any] = {"source": "engine"}
    if beside.source != "medulla":
        ranking["other_kinds"] = _named(beside)
    # Each of the two lists is best first and neither knows the other's scores, so a
    # search over every kind takes from both in turn.
    first = list(filter(None, chain.from_iterable(zip_longest(chosen, beside.order))))
    placed = set(first)
    rest = _candidates(item for i, item in matched.items() if i not in placed)
    return [usable.items[i] for i in first + floor_order(query, rest)], ranking


async def arranged(
    usable: Usable,
    mentions: Callable[[CatalogItem], bool],
    query: str,
    port: RankingPort,
    ask: AskTools | None,
) -> tuple[list[CatalogItem], dict[str, Any]]:
    """The items of a query search, best first, and who ordered them.

    Without an answer of the engine the items that mention a word stand in the order of
    the words, and ``ranking`` says so with the reason.
    """
    matched = {i: item for i, item in usable.items.items() if mentions(item)}
    if ask is None or not any(map(_is_tool, usable.items.values())):
        return await _ordered_by_words(matched, query, port, "")
    chosen, reason = await _chosen(ask, usable)
    if not chosen:
        return await _ordered_by_words(matched, query, port, reason)
    return await _behind(chosen, usable, matched, query, port)


__all__ = [
    "MAX_SINGLE_TOOLS",
    "AskTools",
    "Usable",
    "arranged",
    "port_order",
    "question_scope",
]
