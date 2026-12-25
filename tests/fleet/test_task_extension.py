"""Arbora reads from the connector itself whether it keeps tasks (ARBORA-HOST-R038.9)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import fastmcp.exceptions
import pytest
from fastmcp import FastMCP

from arbora.fleet.tasks_wire import TASKS_EXTENSION_ID
from arbora.security.actor_context import use_actor
from arbora.security.session import use_session
from tests.fleet.external_support import mcp_app, serve
from tests.fleet.test_connection_of_nobody import _by_task, _fleet, _session, _Tasks

pytestmark = pytest.mark.spec("ARBORA-HOST-R038.9")


class _OtherTasks(_Tasks):
    def settings(self) -> dict[str, Any]:
        return {"revision": "another"}


def _notes(*extensions: Any) -> FastMCP:
    server: FastMCP = FastMCP("notes")
    for extension in extensions:
        server.add_extension(extension)

    @server.tool(annotations={"readOnlyHint": True})
    def echo(text: str) -> str:
        return text

    return server


async def _task(mux: Any) -> Any:
    session = _session("ann")
    with use_actor(session.actor), use_session(session):
        return await _by_task(mux, "ann")


async def test_a_connector_that_names_tasks_only_when_asked_takes_a_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with serve(mcp_app(_notes(_Tasks()))) as base:
        mux = _fleet(tmp_path, f"{base}/mcp", monkeypatch)
        try:
            for _ in range(2):
                assert (await _task(mux)).task_id == "one"
            [session] = mux.children["notes"]._sessions
            named = mux.tasks._discovered[session]
            assert TASKS_EXTENSION_ID in named
            # The connection itself is as it was greeted.
            assert session.initialize_result is not None
        finally:
            await mux.aclose()


@pytest.mark.parametrize("extensions", [(), (_OtherTasks(),)], ids=["none", "other"])
async def test_a_connector_that_names_no_or_other_tasks_gets_none(
    extensions: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with serve(mcp_app(_notes(*extensions))) as base:
        mux = _fleet(tmp_path, f"{base}/mcp", monkeypatch)
        try:
            with pytest.raises(fastmcp.exceptions.ToolError, match="did not advertise"):
                await _task(mux)
        finally:
            await mux.aclose()
