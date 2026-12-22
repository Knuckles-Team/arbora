"""Every tool-row site reads through one ``ToolRowReader`` (ARBORA-FLEET-R073.2)."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.fleet.fleet_probe import FleetProbe
from arbora.fleet.tool_discovery import ToolDiscovery
from arbora.fleet.tool_rows import EngineToolRows, ProbeToolRows, ToolRowReader


class _Recording:
    """A reader whose rows are NOT the probe's: a site that bypasses it shows."""

    def __init__(self) -> None:
        self.reads: list[str] = []

    async def rows(
        self, server: str, info: Mapping[str, Any], *, schemas: bool = False
    ) -> list[dict[str, Any]]:
        self.reads.append(server)
        return [{"name": "from_reader", "description": "d", "inputSchema": {}}]

    def resident(self, info: dict[str, Any]) -> dict[str, Any]:
        return info

    async def count(self, server: str, info: Mapping[str, Any]) -> int:
        self.reads.append(server)
        return 1


def _mux(reader: ToolRowReader) -> Any:
    mounts = SimpleNamespace(
        _tool_enabled=lambda server, tool: True, server_prefix=lambda server: "p"
    )
    probe = SimpleNamespace(
        _probe_age_and_staleness=lambda info, now, ttl: (0.0, False)
    )
    return ToolDiscovery(
        fleet=SimpleNamespace(config=RuntimeConfig()),
        children={},
        exposed=set(),
        probe_cache={},
        probe=probe,  # type: ignore[arg-type]
        mounts=lambda: mounts,
        tool_to_server=lambda: {},
        tool_rows=lambda: reader,
        load_catalog=lambda: {},
        tool_dispatchable=lambda name: True,
    )


async def test_the_probe_reader_copies_rows_and_counts_them() -> None:
    info: dict[str, Any] = {"tools": [{"name": "a"}, {"name": "b"}, "not-a-row"]}
    reader = ProbeToolRows()
    rows = await reader.rows("s", info)
    assert [row["name"] for row in rows] == ["a", "b"]
    rows[0]["name"] = "changed"
    assert info["tools"][0]["name"] == "a"
    assert await reader.count("s", {"tools": [{"name": "a"}]}) == 1
    assert await reader.count("s", {}) == 0
    assert isinstance(reader, ToolRowReader)


async def test_the_catalog_detail_reads_through_the_reader() -> None:
    reader = _Recording()
    rows = await _mux(reader)._catalog_detail_tools(
        "srv", "p", {"tools": [{"name": "probe_only"}]}
    )
    assert [row["tool"] for row in rows] == ["from_reader"]
    assert reader.reads == ["srv"]


async def test_the_fleet_listing_reads_through_the_reader() -> None:
    reader = _Recording()
    mux = _mux(reader)
    mux._stamp_catalog_freshness = lambda *a: None
    entry = await mux._catalog_fleet_entry(
        "srv", {"tools": [{"name": "probe_only"}]}, True, 0.0, 1.0, True
    )
    assert entry["tool_count"] == 1
    assert entry["tools"] == ["p_from_reader"] or "from_reader" in entry["tools"][0]
    assert reader.reads == ["srv"]


async def test_the_delegated_server_tools_read_through_the_reader(monkeypatch) -> None:
    from arbora.fleet import child_mounts as module

    monkeypatch.setattr(module, "require_fleet_capability", lambda *a, **k: None)
    from arbora.fleet.child_mounts import ChildMounts

    reader = _Recording()

    async def probe(name: str) -> dict[str, Any]:
        return {"tools": [{"name": "probe_only"}], "error": None}

    mounts: Any = SimpleNamespace(
        _tool_rows=lambda: reader,
        _fleet=SimpleNamespace(config=RuntimeConfig()),
        probe_server=probe,
    )
    rows = await ChildMounts.delegated_server_tools(mounts, "srv")
    assert [row["name"] for row in rows] == ["from_reader"]


async def test_the_discovery_rows_read_through_the_reader() -> None:
    reader = _Recording()
    mux = _mux(reader)
    rows = await mux._discovery_rows(
        "srv",
        {"tools": [{"name": "probe_only"}], "skills": []},
        {"srv": {}},
        set(),
        0.0,
        1.0,
    )
    assert [row["tool"] for row in rows if row["kind"] == "tool"] == ["from_reader"]


# ── R073.2: the engine reader, the pin-lag choice and the flat probe cache ────


class _Port:
    """A structural double of the catalog port's component search and content reads."""

    def __init__(self, tools: dict[str, list[str]], page: int = 2) -> None:
        self.tools = tools
        self.page = page
        self.requests: list[Any] = []
        self.content_reads: list[str] = []

    async def search_components(self, request: Any) -> Any:
        self.requests.append(request)
        names = self.tools.get(request.server_name, [])
        start = int(request.cursor or 0)
        chunk = names[start : start + self.page]
        more = start + self.page < len(names)
        entries = tuple(
            SimpleNamespace(
                component_id=f"c:{request.server_name}/{n}",
                upstream_name=n,
                summary=f"does {n}",
                entry_revision=1,
            )
            for n in chunk
        )
        return SimpleNamespace(
            entries=entries, next_cursor=str(start + self.page) if more else None
        )

    async def component_content(
        self, *, tenant_id: str, component_id: str, **_: Any
    ) -> Any:
        self.content_reads.append(component_id)
        return SimpleNamespace(body=b'{"input_schema": {"type": "object"}}')


def _engine(port: _Port) -> EngineToolRows:
    return EngineToolRows(port, tenant_id="t", scope=contextlib.nullcontext)


@pytest.mark.spec("ARBORA-FLEET-R073.2")
async def test_the_engine_reader_pages_one_server_by_name_and_reads_schemas_on_demand() -> (
    None
):
    port = _Port({"alpha": ["a", "b", "c"], "beta": ["z"]})
    reader = _engine(port)
    rows = await reader.rows("alpha", {"tools": [], "tool_count": 3})
    assert [r["name"] for r in rows] == ["a", "b", "c"]
    assert all("inputSchema" not in r for r in rows) and port.content_reads == []
    assert {r.server_name for r in port.requests} == {"alpha"}
    assert [r.kinds for r in port.requests] == [("tool",), ("tool",)]
    assert await reader.count("beta", {}) == 1
    detailed = await reader.rows("beta", {}, schemas=True)
    assert detailed[0]["inputSchema"] == {"type": "object"}
    assert port.content_reads == ["c:beta/z"]


@pytest.mark.spec("ARBORA-FLEET-R073.2")
async def test_a_server_whose_pack_the_engine_lacks_is_read_from_its_probe() -> None:
    port = _Port({})
    reader = _engine(port)
    info = {"tools": [{"name": "a"}, {"name": "b"}]}
    assert [row["name"] for row in await reader.rows("new", info)] == ["a", "b"]
    assert await reader.count("new", info) == 2
    assert port.requests == []


@pytest.mark.spec("ARBORA-FLEET-R073.2")
def test_the_engine_reader_is_built_for_a_bound_port() -> None:
    from arbora.fleet import tool_rows

    reader = tool_rows.tool_row_reader(
        _Port({}), tenant_id="t", scope=contextlib.nullcontext
    )
    assert isinstance(reader, EngineToolRows)
    assert isinstance(reader, ToolRowReader)


@pytest.mark.spec("ARBORA-FLEET-R073.2")
def test_probe_memory_is_flat_in_catalog_size() -> None:
    reader = _engine(_Port({}))

    def resident(count: int) -> dict[str, Any]:
        info = {
            "tools": [{"name": f"t{i}", "description": "d" * 40} for i in range(count)]
        }
        slim = reader.resident(info)
        return {k: v for k, v in slim.items() if k != "tool_count"} | {
            "n": slim["tool_count"]
        }

    small, large = resident(1_000), resident(50_000)
    assert small["tools"] == [] and large["tools"] == []
    assert (small["n"], large["n"]) == (1_000, 50_000)
    assert len(small["tools_digest"]) == len(large["tools_digest"]) == 64
    assert small["tools_digest"] != large["tools_digest"]
    assert len(json.dumps({**small, "n": 0})) == len(json.dumps({**large, "n": 0}))


def _holding(*names: str) -> Any:
    """An engine catalog that holds the packs of these servers."""
    return SimpleNamespace(
        servers=[
            SimpleNamespace(registration=SimpleNamespace(name=name)) for name in names
        ]
    )


@pytest.mark.spec("ARBORA-FLEET-R073.2")
def test_the_multiplexer_probe_cache_keeps_no_rows_once_the_engine_reader_is_bound() -> (
    None
):
    probe_cache: dict[str, Any] = {}
    reader = _engine(_Port({}))
    probe = FleetProbe(
        fleet=SimpleNamespace(),
        children={},
        sessions={},
        transport=SimpleNamespace(instruction_fields=lambda name: {}),
        probe_cache=probe_cache,
        probe_inflight={},
        probe_tasks=set(),
        child_policy_admitted_tools={},
        discovery_binding_sidechannel={},
        local_discovery_cache_authority={},
        fleet_catalog=lambda: _holding("srv"),
        fleet_catalog_loaded_at=lambda: None,
        tool_rows=lambda: reader,
        mounts=lambda: SimpleNamespace(),
        load_catalog=lambda: {},
    )
    info = {"tools": [{"name": "a"}, {"name": "b"}], "error": None}
    returned = probe._cache_probe("srv", info)
    assert returned is probe_cache["srv"]
    assert returned["tools"] == [] and returned["tool_count"] == 2
    assert "probed_at" in returned


@pytest.mark.spec("ARBORA-FLEET-R101.10")
def test_only_a_connector_probe_is_kept_slim(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pending or external server has no engine rows, so its probe keeps its tools.

    A connector whose pack the engine does not hold yet keeps them as well.
    """
    from arbora.fleet import server_class

    class _Policy:
        def __init__(self, kind: Any) -> None:
            self.server_class = kind

    probe = FleetProbe.__new__(FleetProbe)
    probe._tool_rows = lambda: _engine(_Port({}))
    connector = server_class.ServerClass.CONNECTOR
    for kind, held, kept in (
        (connector, _holding("srv"), False),
        (connector, _holding("other"), True),
        (connector, None, True),
        (server_class.ServerClass.PENDING, _holding("srv"), True),
        (server_class.ServerClass.EXTERNAL, _holding("srv"), True),
    ):
        monkeypatch.setattr(server_class, "policy_for", lambda _n, k=kind: _Policy(k))
        monkeypatch.setattr(probe, "_fleet_catalog", lambda h=held: h, raising=False)
        info = probe._resident("srv", {"tools": [{"name": "t"}]})
        assert bool(info["tools"]) is kept, (kind, held)
