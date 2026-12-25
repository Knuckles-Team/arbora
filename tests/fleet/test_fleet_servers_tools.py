"""``fleet.servers`` and ``fleet.tools``: the two discovery reads.

ARBORA-FLEET-R095: a small model lists what is connected and pages one
server's tools without guessing search words.
"""

from __future__ import annotations

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.fleet import handle_fleet_operation, operations
from arbora.api.registry import Registry
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.server_registry import (
    ServerRegistryView,
    install_registry_view,
    note_record_refusal,
)
from tests.fleet.test_fleet_census_summary import _rows, _served

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-FLEET-R095")]

REGISTRY = Registry(operations())


async def _call(served, op_id, **params):
    return (await handle_fleet_operation(served.context, params, REGISTRY.get(op_id)))[
        "value"
    ]


def _tool(server, name, desc="", annotations=None):
    return CatalogItem(
        f"fleet:tool:{server}/{name}",
        "tool",
        name,
        description=desc,
        server=server,
        schema_fingerprint=f"fp-{name}",
        annotations=annotations,
    )


def _served_two(tmp_path):
    source = _rows(
        _tool("alpha", "list_things", "List things.\nMore."),
        _tool("alpha", "delete_thing"),
        _tool("beta", "get_x", annotations={"readOnlyHint": False}),
    )
    return _served(
        tmp_path,
        source,
        registered=["alpha", "beta", "gamma"],
        health={"beta": {"catalog_refresh_error": "boom"}},
    )


async def test_both_ops_are_registered_reads() -> None:
    for op_id in ("fleet.servers", "fleet.tools"):
        spec = REGISTRY.get(op_id)
        assert spec is not None
        assert spec.effect.value == "read"


async def test_servers_lists_every_server_with_pack_and_reachability(tmp_path) -> None:
    served = _served_two(tmp_path)
    out = await _call(served, "fleet.servers")
    rows = {row["name"]: row for row in out["servers"]}
    assert set(rows) == {"alpha", "beta", "gamma"}
    assert rows["alpha"]["tool_count"] == 2 and rows["alpha"]["reachable"] is True
    assert rows["alpha"]["pack"] == "admitted"
    assert rows["beta"]["reachable"] is False and rows["beta"]["probe_error"] == "boom"
    assert rows["gamma"]["pack"] == "registered_unpublished"
    assert rows["gamma"]["tool_count"] == 0
    assert all(r["description"] and r["last_checked"] for r in rows.values())


@pytest.mark.spec("ARBORA-FLEET-R041.28")
async def test_a_pack_that_this_start_has_not_compared_says_so(tmp_path) -> None:
    served = _served_two(tmp_path)
    waiting = {"alpha", "gamma"}
    served.gateway._catalog_ops._unconfirmed = lambda: waiting
    rows = {r["name"]: r for r in (await _call(served, "fleet.servers"))["servers"]}
    # Its tools stay listed: each call asks the engine for the tool anyway.
    assert rows["alpha"]["pack"] == "not_confirmed" and rows["alpha"]["reachable"]
    assert rows["gamma"]["pack"] == "registered_unpublished"
    waiting.clear()
    rows = {r["name"]: r for r in (await _call(served, "fleet.servers"))["servers"]}
    assert rows["alpha"]["pack"] == "admitted"


@pytest.mark.spec("ARBORA-HOST-R037.7")
async def test_a_server_says_why_its_release_is_not_recorded(tmp_path) -> None:
    served, view = _served_two(tmp_path), ServerRegistryView()
    install_registry_view(view)
    why = "PACK_OWNER_MISMATCH: the pack is of 'a', the wheel declares ['b']"

    async def told() -> dict[str, str | None]:
        rows = (await _call(served, "fleet.servers"))["servers"]
        return {row["name"]: row.get("record_refused") for row in rows}

    note_record_refusal("alpha", why)
    assert await told() == {"alpha": why, "beta": None, "gamma": None}
    note_record_refusal("alpha")
    assert set((await told()).values()) == {None}


async def test_servers_query_filters_name_and_pages(tmp_path) -> None:
    served = _served_two(tmp_path)
    only = await _call(served, "fleet.servers", query="alp")
    assert [r["name"] for r in only["servers"]] == ["alpha"]
    first = await _call(served, "fleet.servers", limit=2)
    assert first["next_cursor"] == "beta"
    rest = await _call(served, "fleet.servers", limit=2, cursor="beta")
    assert [r["name"] for r in rest["servers"]] == ["gamma"]


async def test_tools_pages_name_verb_and_fingerprint(tmp_path) -> None:
    served = _served_two(tmp_path)
    out = await _call(served, "fleet.tools", server="alpha")
    tools = {t["name"]: t for t in out["tools"]}
    assert tools["list_things"]["description"] == "List things."
    assert tools["list_things"]["verb"] == "ask"
    assert tools["delete_thing"]["verb"] == "act"
    assert tools["list_things"]["schema_fingerprint"] == "fp-list_things"
    page = await _call(served, "fleet.tools", server="alpha", limit=1)
    assert len(page["tools"]) == 1 and page["next_cursor"]
    beta = await _call(served, "fleet.tools", server="beta")
    assert beta["tools"][0]["verb"] == "act"  # explicit hint beats the name


async def test_tools_of_an_unknown_server_is_not_found(tmp_path) -> None:
    served = _served_two(tmp_path)
    with pytest.raises(OperationRefused) as refused:
        await _call(served, "fleet.tools", server="gamma")
    assert refused.value.code == "NOT_FOUND"


async def test_servers_pack_shows_rejection_code_and_unadmitted(tmp_path) -> None:
    from arbora.fleet.multiplexer_ops import MultiplexerOps

    served = _served_two(tmp_path)
    ops = served.gateway._catalog(served.caller, "mcp:discover")
    assert isinstance(ops, MultiplexerOps)
    ops._pack_rejections = lambda: {"alpha": "ONTOLOGY_ORPHAN"}
    ops._served_unadmitted = lambda: {"beta"}
    rows = {r["name"]: r for r in (await _call(served, "fleet.servers"))["servers"]}
    assert rows["alpha"]["pack"] == "rejected/ONTOLOGY_ORPHAN"
    assert rows["beta"]["pack"] == "unadmitted"


@pytest.mark.spec("ARBORA-FLEET-R101.31")
async def test_the_server_list_reads_the_catalog_as_often_for_every_fleet(
    tmp_path,
) -> None:
    async def reads(servers: int) -> int:
        count = 0
        names = [f"s{number}" for number in range(servers)]
        rows = _rows(*(_tool(name, "list_things") for name in names))

        async def source():
            nonlocal count
            count += 1
            return await rows()

        served = _served(tmp_path, source, registered=names)
        listed = (await _call(served, "fleet.servers"))["servers"]
        assert {r["description"] for r in listed} == {"1 tools, e.g. list_things"}
        return count

    assert await reads(2) == await reads(40)


async def test_the_server_list_names_no_tool_that_the_caller_may_not_see(
    tmp_path,
) -> None:
    served = _served_two(tmp_path)
    ops = served.gateway._catalog(served.caller, "mcp:discover")

    async def visible(item, _caller):
        return item.name != "delete_thing"

    ops.catalog._visible = visible
    rows = (await _call(served, "fleet.servers"))["servers"]
    assert not [row for row in rows if "delete_thing" in row["description"]]


async def test_before_the_first_read_no_server_is_called_unadmitted(tmp_path) -> None:
    served = _served_two(tmp_path)
    ops = served.gateway._catalog(served.caller, "mcp:discover")
    ops._served_unadmitted = lambda: {"alpha"}
    ops._catalog_read = lambda: False
    rows = {r["name"]: r for r in (await _call(served, "fleet.servers"))["servers"]}
    assert rows["alpha"]["pack"] == rows["gamma"]["pack"] == "not_read"
