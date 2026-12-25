"""The engine chooses the tools of a search over the whole catalog (ARBORA-OPS-R866)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet.catalog_items import CatalogItem, FleetCatalog
from arbora.fleet.multiplexer_ops import MultiplexerOps

SERVERS = 28
TOOLS = 800  # of each server: 22,400 tools


def _tool(server: str, name: str, text: str = "reads one record", **more: Any) -> Any:
    return CatalogItem(
        f"fleet:tool:{server}/{name}",
        "tool",
        name,
        description=text,
        server=server,
        **more,
    )


def _caller(*scopes: str) -> Any:
    return SimpleNamespace(
        tenant="t", principal="p", effective_scopes=frozenset({"mcp:discover", *scopes})
    )


async def _everybody(_item: Any, _caller: Any) -> bool:
    return True


def _ops(items: Any, ranker: Any, visible: Any = _everybody) -> MultiplexerOps:
    async def source() -> Any:
        return items

    ops = MultiplexerOps.__new__(MultiplexerOps)
    ops.catalog = FleetCatalog([source], visible)
    ops.sessions = SimpleNamespace(pinned_items=lambda key: ())  # type: ignore[assignment]
    ops._session_key_for = lambda caller: None

    async def prime(_servers: Any) -> None:
        return None

    ops._prime = prime
    ops.tool_ranker = ranker
    return ops


class _Engine:
    """Answers a fixed choice and keeps what it was asked."""

    def __init__(self, *choice: str) -> None:
        self.choice, self.asked = choice, {}  # type: ignore[var-annotated]

    async def __call__(self, _caller: Any, **asked: Any) -> Any:
        self.asked = asked
        return self.choice


def _ids(page: Any) -> list[str]:
    return [row["id"] for row in page["items"]]


@pytest.mark.spec("ARBORA-OPS-R866")
async def test_the_right_tool_leads_although_the_words_put_it_behind_every_page() -> (
    None
):
    crowd = [
        _tool(f"s{server:02}", f"get_record_{number}")
        for server in range(SERVERS)
        for number in range(TOOLS)
    ]
    wanted = _tool("s27", "zz_ledger", "closes the books; a record of the year")
    engine = _Engine(wanted.id, "fleet:tool:s03/get_record_7")
    ops = _ops([*crowd, wanted], engine)
    page = await ops.find_tools(_caller(), query="record", limit=20)
    assert _ids(page)[:2] == [wanted.id, "fleet:tool:s03/get_record_7"]
    assert len(set(_ids(page))) == 20 and page["ranking"] == {"source": "engine"}
    assert engine.asked["servers"] == [f"s{server:02}" for server in range(SERVERS)]
    assert not engine.asked["tools"]
    # The pages after the first go on without a gap and without a tool twice.
    after = await ops.find_tools(
        _caller(), query="record", limit=20, cursor=page["next_cursor"]
    )
    assert not set(_ids(after)) & set(_ids(page))
    engine.choice = ()
    alone = await ops.find_tools(_caller(), query="record", limit=20)
    assert wanted.id not in _ids(alone), "the words alone do not find it"
    assert alone["ranking"] == {"source": "words", "reason": "no_tool_ranked"}


@pytest.mark.spec("ARBORA-OPS-R866")
async def test_the_question_names_only_what_the_person_and_the_filters_leave() -> None:
    items = [
        _tool("open", "read_a"),
        _tool("open", "read_b"),
        _tool("part", "read_c", group="films"),
        _tool("part", "read_d", group="books"),
        _tool("shut", "read_e", required_scopes=frozenset({"shut:read"})),
    ]
    engine = _Engine(
        "fleet:tool:shut/read_e", "fleet:tool:part/read_d", "fleet:tool:part/read_c"
    )
    ops = _ops(items, engine)
    page = await ops.find_tools(_caller(), query="read")
    assert (engine.asked["servers"], engine.asked["tools"]) == (["open", "part"], [])
    # An answer is checked once more: the engine named a tool that nobody asked for.
    assert "fleet:tool:shut/read_e" not in _ids(page)
    assert _ids(page)[:2] == ["fleet:tool:part/read_d", "fleet:tool:part/read_c"]
    page = await ops.find_tools(_caller(), query="read", groups=("films",))
    assert engine.asked["servers"] == []
    assert engine.asked["tools"] == ["fleet:tool:part/read_c"]
    assert _ids(page) == ["fleet:tool:part/read_c"]
    await ops.find_tools(_caller("shut:read"), query="read", servers=("shut",))
    assert (engine.asked["servers"], engine.asked["tools"]) == (["shut"], [])


@pytest.mark.spec("ARBORA-OPS-R866")
async def test_a_group_too_large_for_one_request_names_its_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("arbora.fleet.tool_search.MAX_SINGLE_TOOLS", 1)
    items = [_tool("s", f"read_{n}", group="g") for n in range(2)]
    items.append(_tool("s", "read_other", group="h"))
    engine = _Engine("fleet:tool:s/read_other", "fleet:tool:s/read_1")
    page = await _ops(items, engine).find_tools(_caller(), query="read", groups=("g",))
    assert (engine.asked["servers"], engine.asked["tools"]) == (["s"], [])
    assert _ids(page) == ["fleet:tool:s/read_1", "fleet:tool:s/read_0"]


@pytest.mark.spec("ARBORA-OPS-R866")
async def test_a_search_over_every_kind_takes_from_both_lists_in_turn() -> None:
    tools = [_tool("s", f"book_{n}") for n in range(3)]
    skills = [
        CatalogItem(f"fleet:skill:s/book-{n}", "skill", f"book-{n}", server="s")
        for n in range(2)
    ]
    engine = _Engine("fleet:tool:s/book_2", "fleet:tool:s/book_0")
    page = await _ops([*tools, *skills], engine).find_tools(_caller(), query="book")
    assert _ids(page) == [
        "fleet:tool:s/book_2",
        "fleet:skill:s/book-0",
        "fleet:tool:s/book_0",
        "fleet:skill:s/book-1",
        "fleet:tool:s/book_1",
    ]
    # No port ranks the skills here, and the answer says so.
    assert page["ranking"]["source"] == "engine"
    assert page["ranking"]["other_kinds"]["source"] == "words"
    engine.asked = {}
    only = await _ops([*tools, *skills], engine).find_tools(
        _caller(), query="book", kinds=("skill",)
    )
    assert not engine.asked and only["ranking"]["source"] == "words"


@pytest.mark.spec("ARBORA-OPS-R866")
async def test_without_the_engine_the_words_order_and_the_answer_says_so() -> None:
    async def down(_caller: Any, **_asked: Any) -> Any:
        raise RuntimeError("engine down")

    items = [_tool("s", "alpha"), _tool("s", "deploy_b", "deploy"), _tool("s", "gamma")]
    ops = _ops(items, down)
    page = await ops.find_tools(_caller(), query="deploy")
    assert _ids(page) == ["fleet:tool:s/deploy_b"]
    assert page["ranking"] == {"source": "words", "reason": "tool_ranking_unavailable"}
    browse = await ops.find_tools(_caller(), browse=True)
    assert _ids(browse) == [item.id for item in items] and "ranking" not in browse


@pytest.mark.spec("ARBORA-OPS-R866")
async def test_rights_that_cannot_be_judged_refuse_the_search() -> None:
    async def unknown(_item: Any, _caller: Any) -> bool:
        raise PermissionError("the rights are not known")

    ops = _ops([_tool("s", "alpha")], _Engine("fleet:tool:s/alpha"), unknown)
    with pytest.raises(PermissionError):
        await ops.find_tools(_caller(), query="alpha")
