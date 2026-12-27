"""Nobody takes a part of a server's list for the whole one (ARBORA-FLEET-R068)."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from mcp import types as mcp_types
from mcp.shared.exceptions import MCPError

from arbora.fleet.child_lists import (
    READS,
    FleetCatalogPageError,
    list_all_prompts,
    list_all_resources,
    list_all_tools,
)
from arbora.fleet.child_payload_bounds import (
    _bounded_descriptor_catalog,
    _bounded_prompt_catalog,
    _bounded_skill_catalog,
)
from arbora.fleet.onboarding_service import served_catalog_digest
from arbora.fleet.release_gate import _ReleaseView

pytestmark = pytest.mark.spec("ARBORA-FLEET-R068")

PAGE = 10


class _Changing:
    """A real server whose cursors belong to one state of its list."""

    def __init__(self, count: int, *, changes: int = 0) -> None:
        self.server: FastMCP[Any] = FastMCP("changing")
        self.count, self.changes, self.asked = count, changes, 0
        for field, method, model in (
            ("tools", "tools/list", self._tools),
            ("prompts", "prompts/list", self._prompts),
            ("resources", "resources/list", self._resources),
        ):
            self.server._mcp_server.add_request_handler(
                method, mcp_types.PaginatedRequestParams, self._paged(field, model)
            )

    def names(self) -> list[str]:
        return [f"item_{number}" for number in range(self.count)]

    def _tools(self, names: list[str]) -> Any:
        schema = {"type": "object"}
        rows = [mcp_types.Tool(name=name, input_schema=schema) for name in names]
        return mcp_types.ListToolsResult(tools=rows)

    def _prompts(self, names: list[str]) -> Any:
        rows = [mcp_types.Prompt(name=name) for name in names]
        return mcp_types.ListPromptsResult(prompts=rows)

    def _resources(self, names: list[str]) -> Any:
        rows = [mcp_types.Resource(name=n, uri=f"data://{n}") for n in names]
        return mcp_types.ListResourcesResult(resources=rows)

    def _paged(self, field: str, result_of: Callable[[list[str]], Any]) -> Any:
        async def handler(_context: Any, params: Any) -> Any:
            self.asked += 1
            cursor = params.cursor if params is not None else None
            state, start = (cursor or f"{self.count}:0").split(":")
            if cursor and self.changes:  # an application starts between two pages
                self.changes -= 1
                self.count += 1
            if int(state) != self.count:
                raise MCPError(mcp_types.INVALID_PARAMS, "invalid or stale list cursor")
            end = int(start) + PAGE
            answer = result_of(self.names()[int(start) : end])
            more = f"{self.count}:{end}" if end < self.count else None
            return answer.model_copy(update={"next_cursor": more})

        return handler


LISTS = (list_all_tools, list_all_prompts, list_all_resources)


@pytest.mark.parametrize("read", LISTS)
@pytest.mark.parametrize("raw", [True, False])
async def test_a_list_that_changes_in_the_middle_is_read_again_from_its_start(
    read: Any, raw: bool
) -> None:
    source = _Changing(35, changes=1)
    async with Client(source.server) as client:
        found = await read(client.session if raw else client)
    assert [entry.name for entry in found] == source.names()
    assert len(found) == 36 and source.asked == 2 + 4


@pytest.mark.parametrize("raw", [True, False])
async def test_a_list_that_never_stands_still_is_refused_by_name(raw: bool) -> None:
    source = _Changing(35, changes=1_000)
    async with Client(source.server) as client:
        session = client.session if raw else client
        with pytest.raises(FleetCatalogPageError, match="list_tools changed during"):
            await list_all_tools(session)
    assert source.asked == 2 * READS


async def test_a_client_that_would_stop_at_a_repeated_cursor_is_read_page_by_page() -> (
    None
):
    async def listed(*, cursor: str | None = None) -> Any:
        return SimpleNamespace(resources=[cursor], next_cursor="again")

    client = SimpleNamespace(list_resources=lambda: ["part"], list_resources_mcp=listed)
    with pytest.raises(FleetCatalogPageError, match="cursor repeated"):
        await list_all_resources(client)


async def test_the_release_and_the_digest_see_every_page() -> None:
    source = _Changing(35)
    async with Client(source.server) as client:
        shown = await _ReleaseView(client.session).list_resources()
        assert len(shown) == 35
        before = await served_catalog_digest(client.session, [])
        source.count += 1
        assert await served_catalog_digest(client.session, []) != before


@pytest.mark.spec("ARBORA-FLEET-R069")
def test_no_list_has_a_bound_on_how_many_it_holds() -> None:
    many = range(9_700)

    def resources(scheme: str) -> list[Any]:
        return [SimpleNamespace(uri=scheme.format(n), description="") for n in many]

    rows = [{"name": f"p{n}"} for n in many]
    prompts = [SimpleNamespace(**row) for row in rows]
    listed = _bounded_descriptor_catalog(prompts, key="name", family="prompt")
    assert listed == rows
    skills = resources("skill://skill-{}/SKILL.md")
    assert len(_bounded_skill_catalog(skills)) == len(many)
    assert len(_bounded_prompt_catalog(resources("prompt://demo/p{}"))) == len(many)


@pytest.mark.spec("ARBORA-FLEET-R069")
def test_one_entry_has_its_bound() -> None:
    huge = SimpleNamespace(name="p", description="x" * (5 << 20))
    with pytest.raises(RuntimeError, match="prompt catalog exceeded its boundary"):
        _bounded_descriptor_catalog([huge], key="name", family="prompt")
