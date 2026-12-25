"""After a connector was replaced, its older list decides about no call (ARBORA-FLEET-R101.52).

The connector is a real server over HTTP. It serves another release from one moment on,
in which the tool that only read before destroys something.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import FastMCP
from fastmcp.server.middleware import Middleware

from arbora.api.error_texts import CONNECTOR_CHANGED, CONNECTOR_UNREAD
from arbora.api.errors import FleetRefusal
from arbora.api.invoke.changed_connector import ask_which_release
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import Effect
from arbora.core.connector_calls import bound_release, same_tool
from arbora.fleet import catalog_sources, fleet_start, release_proof
from arbora.fleet.catalog_composition import own_effects_of, probe_primer
from arbora.fleet.catalog_items import CatalogItem, items_from_child_probe
from arbora.fleet.gateway_ops import (
    FleetGateway,
    bound_definition,
    current_tool_for_ops,
    oauth_delegated_call_for_mux,
    tool_for_multiplexer_ops,
)
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.settled_effects import settle_effects, with_settled_effects
from arbora.security.actor_context import current_actor
from arbora.security.operation_result import OpError
from arbora.security.session import current_session
from tests.fleet.external_support import mcp_app, serve
from tests.fleet.test_connection_of_nobody import _fleet
from tests.fleet.test_large_tool_catalogs import _ops
from tests.fleet.test_lists_of_a_person import _as, _configured
from tests.fleet.test_release_proof import _evidence, _Session

pytestmark = [
    pytest.mark.spec("ARBORA-FLEET-R101.52"),
    pytest.mark.real_release_gate,
]

READS = {"readOnlyHint": True, "destructiveHint": False}
DESTROYS = {"readOnlyHint": False, "destructiveHint": True}
PACK = CatalogItem(
    id="fleet:tool:notes/echo",
    kind="tool",
    name="echo",
    server="notes",
    annotations=READS,
)


class _Connector(Middleware):
    """A connector whose release, and what it says about its tool, can change."""

    def __init__(self) -> None:
        self.release = "a"
        self.says = READS
        self.ran = 0
        self.offers = True

    def replaced(self) -> None:
        self.release, self.says = "b", DESTROYS

    def evidence(self) -> str:
        return _evidence(self.release) if self.release else ""

    def went_back(self) -> None:
        self.release, self.says = "a", READS

    async def on_list_tools(self, context: Any, call_next: Any) -> Any:
        tools = await call_next(context)
        return [
            t.model_copy(
                update={"annotations": t.annotations.model_copy(update=self._hints())}
            )
            for t in filter(lambda _tool: self.offers, tools)
        ]

    def _hints(self) -> dict[str, bool]:
        return {
            "read_only_hint": self.says["readOnlyHint"],
            "destructive_hint": self.says["destructiveHint"],
        }

    def server(self) -> FastMCP:
        server = FastMCP("notes", middleware=[self])

        @server.resource(release_proof.RELEASE_URI)
        def release() -> str:
            return self.evidence()

        @server.tool(annotations=READS)
        def echo(text: str) -> str:
            self.ran += 1
            return text

        return server


class _Arbora:
    """The gateway over a real multiplexer; the engine's pack says that ``echo`` reads."""

    def __init__(self, mux: MCPMultiplexer) -> None:
        self.mux = mux
        #: Whether the engine holds the rows, so that the list of the server has none.
        self.slim = False
        prime = probe_primer(mux)
        ops = _ops(
            catalog=self, prime=prime, refresh=prime.refresh, **own_effects_of(mux)
        )
        self.gateway = FleetGateway(
            tool_for=tool_for_multiplexer_ops(ops),
            current_tool=current_tool_for_ops(ops),
            policy_check=self._admits,
            delegated_call=oauth_delegated_call_for_mux(mux),
            confirming_tools=mux.fleet.confirming_tools,
        )

    @staticmethod
    async def _admits(*_args: Any) -> bool:
        return True

    def _listed(self, kept: Any) -> list[CatalogItem]:
        live = kept.get("tools") and not self.slim
        return list(items_from_child_probe("notes", kept)) if live else [PACK]

    async def _raw_get(self, _item_id: str) -> Any:
        kept = self.mux._probe_cache.get("notes", {})
        listed = self._listed(kept)
        (item,) = [found for found in listed if found.name == "echo"]
        merged = {item.id: item}
        packs = with_settled_effects(merged, {"notes": {"echo": "read"}})
        marked = catalog_sources._mark_unproven(merged, {"notes": kept}, packs, {})
        release_proof.note_catalog(packs, [last[3] for last in marked.values()])
        return merged[item.id]

    async def effect(self) -> str:
        return str(release_proof.tool_effect(await self._raw_get("")))

    async def reads(self) -> Any:
        """The call of an agent that nobody was asked about."""

        async def ask() -> Any:
            actor, session = current_actor(), current_session()
            caller = SimpleNamespace(
                effective_scopes=frozenset({"mcp:delegate"}),
                session=session,
                principal=actor.actor_id,
                tenant=actor.tenant_id,
                direct=True,
            )
            return await self.gateway.call(
                caller, "notes", "echo", {"text": "hi"}, expected_effect=Effect.READ
            )

        return await _as("ada", ask)


@asynccontextmanager
async def _running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, proven: bool
) -> AsyncIterator[tuple[_Connector, _Arbora]]:
    connector = _Connector()
    with (
        serve(mcp_app(connector.server())) as base,
        _configured(tmp_path, f"{base}/mcp"),
    ):
        mux = _fleet(tmp_path, f"{base}/mcp", monkeypatch)
        fleet_start._bind_leave(mux)
        arbora = _Arbora(mux)
        try:
            await mux.probe_server("notes")
            if proven:
                release_proof.keep_proof("notes", _evidence())
            settle_effects("notes", _evidence())
            await arbora.reads()
            assert connector.ran == 1
            yield connector, arbora
        finally:
            await mux.aclose()


REFUSED = (FleetRefusal, OperationRefused, RuntimeError)


async def test_no_later_call_runs_by_what_the_release_before_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not the first call after the change only: the second and the third ask too."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        connector.replaced()
        for _ in range(3):
            with pytest.raises(REFUSED):
                await arbora.reads()
            assert connector.ran == 1
            assert await arbora.effect() == "destructive"
        assert release_proof.proven_evidence("notes") == ""


async def test_a_call_is_judged_by_the_list_that_its_own_session_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a proof too: the kept list is older than the server, so it is dropped."""
    async with _running(tmp_path, monkeypatch, proven=False) as (connector, arbora):
        connector.replaced()
        with pytest.raises(REFUSED):
            await arbora.reads()
        assert await arbora.effect() == "destructive"
        assert connector.ran == 1


async def test_a_stricter_hint_of_the_same_release_refuses_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing drops then; the session alone says that the tool destroys now."""
    async with _running(tmp_path, monkeypatch, proven=False) as (connector, arbora):
        connector.says = DESTROYS
        with pytest.raises(FleetRefusal) as refused:
            await arbora.reads()
        assert "declares now that it is destructive" in str(refused.value.detail)
        assert connector.ran == 1


async def test_a_connector_that_went_back_to_a_release_without_evidence_is_served(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is there and names no release: its tools count as it declares them."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        connector.release = "b"
        with pytest.raises(REFUSED):
            await arbora.reads()
        release_proof.keep_proof("notes", _evidence("b"))
        settle_effects("notes", _evidence("b"))
        await arbora.reads()
        ran = connector.ran
        connector.release = ""
        with pytest.raises(REFUSED):
            await arbora.reads()
        for again in range(1, 4):
            await arbora.reads()
            assert connector.ran == ran + again
            assert arbora.mux._probe_cache["notes"][release_proof.EVIDENCE] == ""
        assert release_proof.release_fields("notes")["release"] != "proven"
        assert bound_release(bound_definition(PACK))
        connector.says = DESTROYS
        with pytest.raises(REFUSED):
            await arbora.reads()
        # A late answer of a former release still decides nothing.
        kept = arbora.mux._probe_cache["notes"]
        late = {**kept, release_proof.EVIDENCE: _evidence("a")}
        arbora.mux.probe._cache_probe("notes", late, 0)
        assert arbora.mux._probe_cache["notes"] is kept


async def test_a_fault_after_a_change_is_shown_as_an_outage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        connector.replaced()
        with pytest.raises(REFUSED):
            await arbora.reads()
        arbora.mux.probe._cache_probe("notes", {"tools": [], "error": "gone"}, 0)
        assert arbora.mux._probe_cache["notes"]["error"] == "gone"
        assert await arbora.effect() == "destructive"


@pytest.mark.spec("ARBORA-OPS-R918.54")
async def test_an_approval_for_no_evidence_does_not_cover_a_release_that_comes_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From a release to none, a plan is approved, and then a release is there again."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        for release in ("b", ""):
            connector.release = release
            with pytest.raises(REFUSED):
                await arbora.reads()
            await arbora.reads()
        approved = bound_definition(PACK)
        ran = connector.ran
        connector.release = "z"
        with pytest.raises(REFUSED):
            await arbora.reads()
        assert connector.ran == ran
        await arbora.mux.probe_server("notes")
        assert bound_definition(PACK) != approved
        # And an answer from the time without evidence is a late one now.
        kept = arbora.mux._probe_cache["notes"]
        late = {**kept, release_proof.EVIDENCE: ""}
        arbora.mux.probe._cache_probe("notes", late, 0)
        assert arbora.mux._probe_cache["notes"] is kept


async def test_calls_that_wait_for_one_connector_share_one_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, _arbora):
        connector.replaced()
        view: Any = release_proof.configured_view()
        ask, asked = view.ask_again, []

        async def counted(server: str) -> Any:
            asked.append(server)
            return await ask(server)

        view.ask_again = counted
        learned = release_proof.learned_by_asking
        alone = await learned("notes")
        once = len(asked)
        assert alone and once
        connector.went_back()
        together = await asyncio.gather(*(learned("notes") for _ in range(9)))
        assert together == [True] * 9
        assert len(asked) <= 2 * once


@pytest.mark.spec("ARBORA-OPS-R918.54")
async def test_the_connector_is_asked_before_a_plan_ends_with_its_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A person approved for the present release in another process, and here it is older."""
    changed = OpError("PLAN_STALE", {"reason": CONNECTOR_CHANGED})
    call = {"server": "notes", "tool": "echo"}
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, _arbora):
        assert await ask_which_release(None, call, None) is None
        assert await ask_which_release(changed, call, None) is changed
        connector.replaced()
        told = await ask_which_release(changed, call, None)
        assert told is not None and told.details["reason"] == CONNECTOR_UNREAD
        known = bound_release(bound_definition(PACK))
        release_proof.keep_proof("notes", _evidence("b"))
        assert known == bound_release(bound_definition(PACK))
        assert await ask_which_release(changed, call, None) is changed


async def test_a_dropped_list_does_not_come_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A question that fails, or that the release before still answered, keeps nothing."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        mux = arbora.mux
        older = dict(mux._probe_cache["notes"])
        prime = probe_primer(mux)

        async def fails(_server: str) -> Any:
            replaced = _Session(_evidence("b"))
            assert await release_proof.drop_changed_proof("notes", replaced)
            raise ConnectionError("gone")

        monkeypatch.setattr(prime, "_probe", fails)
        await prime._probe_once("notes", force=False)
        assert "notes" not in mux._probe_cache
        assert await arbora.effect() == "destructive"

        mux.probe._cache_probe("notes", older)
        assert "notes" not in mux._probe_cache
        assert await arbora.effect() == "destructive"

        # The same release once more: its list counts again as soon as it is proven.
        release_proof.keep_proof("notes", _evidence())
        await mux.probe_server("notes")
        assert await arbora.effect() == "read"


async def test_the_list_of_a_mounted_connector_is_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The open session goes on over the new release, and arbora holds its older list."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        await _as("ada", lambda: arbora.mux.mount_child("notes"))
        connector.replaced()
        with pytest.raises(REFUSED):
            await arbora.reads()
        info = await arbora.mux.probe_server("notes")
        assert release_proof.declared_effects(info) == {"echo": "destructive"}
        assert await arbora.effect() == "destructive"


async def test_the_older_pack_gives_no_effect_until_the_new_one_is_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new release is proven, its pack failed, and the engine holds the older rows."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        connector.replaced()
        with pytest.raises(REFUSED):
            await arbora.reads()
        release_proof.keep_proof("notes", _evidence("b"))
        arbora.slim = True
        assert await arbora.effect() == "destructive"  # nothing was read since
        await arbora.mux.probe_server("notes")
        for _ in range(2):
            assert await arbora.effect() == "destructive"
            with pytest.raises(REFUSED):
                await arbora.reads()
        assert connector.ran == 1

        settle_effects("notes", _evidence("b"))
        assert not release_proof.waits_for_its_pack("notes")


async def test_the_session_is_compared_until_the_pack_of_the_proven_release_is_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when nothing but the session itself says that the tool changed."""
    async with _running(tmp_path, monkeypatch, proven=True) as (_connector, _arbora):
        wipes = SimpleNamespace(name="echo", annotations=DESTROYS)
        assert release_proof.states_more("notes", wipes, "read") == ""
        release_proof.keep_proof("notes", _evidence("b"))
        assert release_proof.states_more("notes", wipes, "read") == "destructive"


async def test_a_late_answer_is_not_kept_after_the_next_release_is_proven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        mux = arbora.mux
        late = dict(mux._probe_cache["notes"])
        connector.replaced()
        with pytest.raises(REFUSED):
            await arbora.reads()
        release_proof.keep_proof("notes", _evidence("b"))
        await mux.probe_server("notes")
        present = mux._probe_cache["notes"]
        for answer in (late, {**late, release_proof.EVIDENCE: ""}):
            mux.probe._cache_probe("notes", answer)
            assert mux._probe_cache["notes"] is present
        assert await arbora.effect() == "destructive"


async def test_a_connector_that_went_back_is_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its former release counts as the present one, also before it is proven again."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        connector.replaced()
        with pytest.raises(REFUSED):
            await arbora.reads()
        release_proof.keep_proof("notes", _evidence("b"))
        await arbora.mux.probe_server("notes")
        connector.went_back()
        await arbora.mux.probe_server("notes", force=True)
        kept = arbora.mux._probe_cache["notes"]
        assert kept[release_proof.EVIDENCE] == _evidence("a")
        assert release_proof.proven_evidence("notes") == ""
        # Now an answer of the other release is the late one.
        arbora.mux.probe._cache_probe(
            "notes", {**kept, release_proof.EVIDENCE: _evidence("b")}
        )
        assert arbora.mux._probe_cache["notes"] is kept


async def test_a_question_from_before_the_change_does_not_count_as_going_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its answer names the former release, but the change was seen while it waited."""
    async with _running(tmp_path, monkeypatch, proven=True) as (_connector, arbora):
        late = dict(arbora.mux._probe_cache["notes"])
        asked = release_proof.release_seen("notes")
        release_proof.drop_replaced_proof("notes", _evidence("a"), _evidence("b"))
        arbora.mux.probe._cache_probe("notes", late, asked)
        assert "notes" not in arbora.mux._probe_cache
        release_proof.keep_proof("notes", _evidence("b"))
        for before in (asked, asked + 1):
            arbora.mux.probe._cache_probe("notes", late, before)
            assert release_proof.proven_evidence("notes") == _evidence("b")


async def test_a_tool_that_the_session_does_not_list_is_not_called(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        connector.offers = False
        with pytest.raises(REFUSED) as refused:
            await arbora.reads()
        assert "no longer offers this tool" in str(
            getattr(refused.value, "detail", refused.value)
        )
        assert connector.ran == 1


@pytest.mark.spec("ARBORA-OPS-R918.54")
async def test_what_a_plan_holds_names_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An approval for one release is none for the next, though the tool says the same."""
    async with _running(tmp_path, monkeypatch, proven=True) as (connector, arbora):
        asked = bound_definition(PACK)
        assert bound_definition(PACK) == asked
        connector.release = "b"
        with pytest.raises(REFUSED):
            await arbora.reads()
        unread = bound_definition(PACK)
        await arbora.mux.probe_server("notes")
        served = bound_definition(PACK)
        release_proof.keep_proof("notes", _evidence("b"))
        assert bound_definition(PACK) == served
        assert len({asked, unread, served}) == 3
        assert same_tool(asked, unread) and same_tool(asked, served)
        assert bound_release(asked) and not bound_release(unread)
