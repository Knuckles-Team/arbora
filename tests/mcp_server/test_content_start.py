"""Arbora's content loads after it serves, and no request sees half of it (ARBORA-HOST-R051.2)."""

from __future__ import annotations

import asyncio
import itertools
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.prompts import Prompt
from fastmcp.resources import TextResource
from fastmcp.skills.provider import SkillsDirectoryProvider
from mcp.shared.exceptions import MCPError
from pydantic import AnyUrl

from arbora.content import InstalledContentError
from arbora.mcp_server.content_start import (
    CONTENT_EDGES,
    INITIAL,
    TERMINALS,
    ContentEvent,
    ContentStart,
    ContentState,
    ContentTransitionRefused,
    transition,
)

pytestmark = pytest.mark.spec("ARBORA-HOST-R051.2")
S, E = ContentState, ContentEvent
SKILLS_EXTENSION = "io.modelcontextprotocol/skills"


def _text(uri: str) -> TextResource:
    return TextResource(uri=AnyUrl(uri), name=uri, text="body")


def _work() -> str:
    return "ran"


class _Host:
    """A server with one tool, whose content is built when the test says so."""

    def __init__(self, tmp_path: Path, wait_s: float = 20.0) -> None:
        self.may_build = threading.Event()
        self.builds = 0
        self.fault: Exception | None = None
        skill = tmp_path / "skills" / "alpha"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: alpha\ndescription: a\n---\n# a\n")
        self._skills = tmp_path / "skills"
        self.mcp: FastMCP[Any] = FastMCP("t")
        self.mcp.tool(_work, name="work")
        self.mcp.add_resource(_text("own://page"))
        self.content = ContentStart(self.mcp, self._build, wait_s).attach()

    def _build(self, target: FastMCP[Any]) -> None:
        self.builds += 1
        self.may_build.wait(10)
        target.add_resource(_text("ontology://a/a.ttl"))
        target.add_prompt(Prompt.from_function(lambda: "text", name="triage"))
        target.add_provider(SkillsDirectoryProvider(self._skills))
        if self.fault is not None:
            raise self.fault


@pytest.fixture
def host(tmp_path: Path) -> _Host:
    return _Host(tmp_path)


@pytest.mark.parametrize(("state", "event"), list(itertools.product(S, E)))
def test_every_pair_moves_or_is_refused(
    state: ContentState, event: ContentEvent
) -> None:
    expected = CONTENT_EDGES.get((state, event))
    if expected is not None:
        assert transition(state, event) is expected
        assert state not in TERMINALS
        return
    with pytest.raises(ContentTransitionRefused) as refused:
        transition(state, event)
    assert (refused.value.from_state, refused.value.event) == (state, event)
    assert "CONTENT_TRANSITION_ILLEGAL" in str(refused.value)


def test_every_state_is_reached() -> None:
    assert {INITIAL, *CONTENT_EDGES.values()} == set(S)


READS: dict[str, Callable[[Client[Any]], Any]] = {
    "prompts/list": lambda c: c.list_prompts(),
    "prompts/get": lambda c: c.get_prompt("triage"),
    "resources/list": lambda c: c.list_resources(),
    "resources/templates/list": lambda c: c.list_resource_templates(),
    "resources/read": lambda c: c.read_resource("ontology://a/a.ttl"),
    "resources/read of a skill": lambda c: c.read_resource("skill://alpha/SKILL.md"),
}


@pytest.mark.parametrize("read", READS.values(), ids=READS)
async def test_a_request_for_content_waits_and_gets_all_of_it(
    host: _Host, read: Callable[[Client[Any]], Any]
) -> None:
    async with Client(host.mcp) as client:
        host.content.begin()
        asked = asyncio.ensure_future(read(client))
        ran = await client.call_tool("work", {})
        assert ran.data == "ran"
        assert not asked.done()
        host.may_build.set()
        assert await asked is not None
        listed = {str(r.uri) for r in await client.list_resources()}
        prompts = [p.name for p in await client.list_prompts()]
    assert {"own://page", "ontology://a/a.ttl", "skill://alpha/SKILL.md"} <= listed
    assert prompts == ["triage"]
    assert host.content.state is S.SERVED
    assert host.builds == 1


async def test_many_requests_at_once_hand_the_content_over_once(host: _Host) -> None:
    async with Client(host.mcp) as client:
        asked = [asyncio.ensure_future(client.list_resources()) for _ in range(40)]
        await asyncio.sleep(0.1)
        host.may_build.set()
        lists = [
            sorted(str(r.uri) for r in answer)
            for answer in asked and await asyncio.gather(*asked)
        ]
    assert all(one == lists[0] for one in lists)
    assert len(lists[0]) == len(set(lists[0]))
    assert host.builds == 1


async def test_after_the_bound_the_answer_is_loading_and_never_unknown(
    tmp_path: Path,
) -> None:
    host = _Host(tmp_path, wait_s=0.1)
    async with Client(host.mcp) as client:
        with pytest.raises(MCPError, match="CONTENT_LOADING"):
            await client.read_resource("skill://alpha/SKILL.md")
        host.may_build.set()
        while host.content.state is S.LOADING:
            await asyncio.sleep(0.01)
        assert await client.read_resource("skill://alpha/SKILL.md")


async def test_unreadable_content_is_named_and_the_tools_work(
    host: _Host, caplog: pytest.LogCaptureFixture
) -> None:
    host.fault = InstalledContentError("a-package")
    host.may_build.set()
    async with Client(host.mcp) as client:
        for _ in range(2):
            with pytest.raises(MCPError, match="CONTENT_NOT_LOADED") as refused:
                await client.list_prompts()
        assert (await client.call_tool("work", {})).data == "ran"
    assert "a-package" not in str(refused.value)
    assert "a-package" in caplog.text
    report = host.content.probe()
    assert report["status"] == "degraded"
    assert report["detail"] == {"state": "failed", "package": "a-package"}


async def test_the_skills_methods_are_announced_before_the_content_is_there(
    host: _Host,
) -> None:
    async with Client(host.mcp) as client:
        assert SKILLS_EXTENSION in str(client.server_capabilities)
        assert host.content.state is S.WAITING
    assert host.content.probe()["status"] == "ok"


@pytest.mark.spec("ARBORA-HOST-R051.2")
@pytest.mark.parametrize("state", ContentState)
def test_ready_names_content_that_is_not_there(state: ContentState) -> None:
    """Loaded content is there: the first request hands it over."""
    from arbora.observability.runtime_health import content_field

    there = state in (ContentState.LOADED, ContentState.SERVED)
    check = {"name": "installed_content", "detail": {"state": state.value}}
    report = {"checks": [{"name": "engine"}, check]}
    assert content_field(report) == ({} if there else {"content": state.value})


@pytest.mark.spec("ARBORA-HOST-R051.2")
def test_ready_says_nothing_that_it_does_not_know() -> None:
    from arbora.observability.runtime_health import content_field

    check = {"name": "installed_content", "detail": {"state": "/a/path"}}
    assert content_field({"checks": [check]}) == {}
    assert content_field({"checks": []}) == {}
