"""A call asks the engine whether it still holds the tool (ARBORA-FLEET-R101.41)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.call_facts import call_facts
from arbora.core.fleet_errors import ToolNotCallable
from arbora.fleet.admission import Facts
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.engine_standing import Component, EngineStanding, Standing

pytestmark = [pytest.mark.spec("ARBORA-FLEET-R101.41"), pytest.mark.asyncio]
HELD = Standing(Component("published", 3), Component("published", 2))
ITEM = CatalogItem("fleet:tool:one/list", "tool", "list", server="one", held=(3, 2))


class Engine:
    """An engine whose records change, and a catalog that was read before."""

    def __init__(self) -> None:
        self.now: Standing | Exception = HELD
        self.item: CatalogItem | None = ITEM
        self.newer: CatalogItem | None = ITEM
        self.asked = self.reads = 0
        self.out = Facts()
        self._running: asyncio.Task[None] | None = None
        self.standing = EngineStanding(
            self._ask, self._advance, known=lambda _server: self.out
        )

    async def _ask(self, _server: str, _part: Any) -> Standing:
        self.asked += 1
        if isinstance(self.now, Exception):
            raise self.now
        return self.now

    async def _advance(self, **_again: Any) -> bool:
        """One read for everybody who waits, as the reader has it."""
        began_after = self._running is None
        if self._running is None:
            self._running = asyncio.create_task(self._read())
        await asyncio.shield(self._running)
        return began_after

    async def _read(self) -> None:
        self.reads += 1
        await asyncio.sleep(0)
        self.item = self.newer
        self._running = None

    async def _find(self) -> CatalogItem | None:
        return self.item

    async def call(self, **options: Any) -> CatalogItem | None:
        return await self.standing.current(
            "one", ("tool", "list"), self._find, **options
        )

    async def refused(self) -> str:
        with pytest.raises(OperationRefused) as refusal:
            await self.call()
        assert refusal.value.code == "UNAVAILABLE"
        return str(refusal.value.details["reason"])


@pytest.mark.parametrize(
    ("now", "reason"),
    [
        (replace(HELD, part=Component("withdrawn", 4)), "no longer holds it"),
        (replace(HELD, part=Component("retired", 4)), "no longer holds it"),
        (replace(HELD, server=Component("withdrawn", 3)), "no longer holds the pack"),
        (OSError("engine away"), "the engine cannot be asked"),
    ],
)
async def test_a_kept_catalog_admits_no_call_of_what_the_engine_took_away(
    now: Any, reason: str
) -> None:
    engine = Engine()
    assert await engine.call() is ITEM
    engine.now = now
    assert reason in await engine.refused()
    assert engine.reads == 0


async def test_a_newer_pack_is_read_once_before_the_calls_are_judged() -> None:
    engine = Engine()
    engine.now = replace(HELD, part=Component("published", 4))
    engine.newer = replace(ITEM, held=(4, 2), effect_override="destructive")
    found = await asyncio.gather(*(engine.call() for _ in range(5)))
    assert found == [engine.newer] * 5 and engine.reads == 1


async def test_a_pack_that_changes_during_the_read_refuses_the_call() -> None:
    engine = Engine()
    engine.now = replace(HELD, server=Component("published", 5))
    engine.newer = replace(ITEM, held=(3, 4))
    assert "changing now" in await engine.refused()


async def test_a_tool_without_a_pack_keeps_its_own_rules() -> None:
    engine = Engine()
    engine.now = Standing(None, None)
    engine.item = plain = replace(ITEM, held=None)
    assert await engine.call() is plain and engine.reads == 0

    # The engine has a record, and the catalog serves the server without its pack.
    engine.now, engine.newer = HELD, plain
    assert await engine.call() is plain
    assert await engine.call() is plain and engine.reads == 1


async def test_one_invocation_asks_once_and_again_before_the_dispatch() -> None:
    engine = Engine()
    with call_facts():
        await engine.call()
        await engine.call()
        assert engine.asked == 1
        engine.now = replace(HELD, server=Component("withdrawn", 3))
        with pytest.raises(OperationRefused):
            await engine.call(shared=False)
    with call_facts():
        assert "no longer holds the pack" in await engine.refused()


async def _hidden(_item: Any) -> None:
    raise ToolNotCallable("hidden")


@pytest.mark.spec("ARBORA-FLEET-R101.43")
@pytest.mark.parametrize(
    ("now", "out"),
    [
        (replace(HELD, part=Component("withdrawn", 4)), Facts()),
        (replace(HELD, server=Component("withdrawn", 3)), Facts()),
        (replace(HELD, recorded=Facts(switched_off=True)), Facts()),
        (replace(HELD, server=Component("published", 9)), Facts()),
        (HELD, Facts(damaged=True)),
    ],
    ids=["tool", "pack", "switch", "changing", "this process"],
)
async def test_a_reason_is_given_only_to_who_may_use_it(now: Any, out: Facts) -> None:
    engine = Engine()
    engine.now, engine.out = now, out
    assert await engine.refused()
    with pytest.raises(ToolNotCallable):
        await engine.call(admit=_hidden)


async def test_the_engine_is_asked_before_the_memory_of_this_process() -> None:
    engine = Engine()
    engine.out = Facts(damaged=True)
    assert "damaged" in await engine.refused() and engine.asked == 1

    async def ended(_server: str, _part: Any) -> Standing:
        engine.out = Facts()  # the newer record of the engine ends it
        return HELD

    standing = EngineStanding(ended, engine._advance, known=lambda _name: engine.out)
    assert await standing.current("one", ("tool", "list"), engine._find) is ITEM
