"""A restart reads the component bodies from one record (ARBORA-FLEET-R067.2)."""

from __future__ import annotations

import asyncio
import hashlib
import zlib
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.catalog_reader import (
    ComponentContent,
    FleetCatalogReader,
)
from arbora.fleet.declarations import KnownBodies
from arbora.fleet.stored_bodies import StoredBodies, pack_bodies, unpack_bodies
from tests.test_fleet_catalog_reader import (
    SERVER_COMPONENT,
    TOOL_COMPONENT,
    FakeFleetCatalogPort,
    component_page,
    content,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R067.2")


def _named(entry: Any) -> Any:
    body = content(entry).body
    return replace(entry, content_digest=f"sha256:{hashlib.sha256(body).hexdigest()}")


SERVER_ENTRY, TOOL_ENTRY = _named(SERVER_COMPONENT), _named(TOOL_COMPONENT)


class _Engine:
    """The record, and one catalog port per start that counts the single reads."""

    def __init__(self) -> None:
        self.record: bytes | None = None
        self.writes = 0
        self.fails = False
        self.port: Any = None

    async def fetch(self) -> bytes | None:
        if self.fails:
            raise RuntimeError("the store answers nothing")
        return self.record

    async def store(self, record: bytes) -> None:
        self.record = record
        self.writes += 1

    def start(self, tool: Any = TOOL_ENTRY) -> tuple[FleetCatalogReader, list[str]]:
        """A new process: nothing in memory."""
        singles: list[str] = []

        class Port(FakeFleetCatalogPort):
            async def component_content(self, **named: Any) -> ComponentContent:
                singles.append(named["component_id"])
                return await super().component_content(**named)

        port = self.port = Port(component_pages=[component_page(SERVER_ENTRY, tool)])
        bodies = StoredBodies(KnownBodies(), fetch=self.fetch, store=self.store)
        return FleetCatalogReader(port, bodies=bodies), singles


async def _bodies(reader: FleetCatalogReader) -> list[bytes]:
    (server,) = (await reader.read()).servers
    return [server.content.body, *(item.content.body for item in server.provides)]


async def test_a_second_start_reads_no_single_body_and_writes_nothing() -> None:
    engine = _Engine()
    first, singles = engine.start()
    served = await _bodies(first)
    await first.save_bodies()
    assert len(singles) == 2 and engine.writes == 1
    assert engine.port.listings == 2  # nothing moved while the bodies were read

    second, singles = engine.start()
    assert await _bodies(second) == served
    await second.save_bodies()
    assert singles == [] and engine.writes == 1
    assert engine.port.listings == 1  # the listing is the whole read


async def test_a_changed_component_is_the_only_one_that_is_read() -> None:
    engine = _Engine()
    first, _ = engine.start()
    await first.read()
    await first.save_bodies()

    changed = _named(replace(TOOL_COMPONENT, upstream_name="searches"))
    second, singles = engine.start(changed)
    assert await _bodies(second) == [content(SERVER_ENTRY).body, b"searches-body"]
    assert singles == [changed.component_id]
    await second.save_bodies()
    assert engine.writes == 2
    # The body that nobody serves any more has left the record.
    assert engine.record is not None
    assert content(TOOL_ENTRY).body not in unpack_bodies(engine.record)


async def test_a_foreign_body_in_the_record_is_never_served() -> None:
    """Whoever writes the record cannot name a body: its own bytes do."""
    engine = _Engine()
    engine.record = pack_bodies([b"forged", content(SERVER_ENTRY).body])
    reader, singles = engine.start()
    assert b"forged" not in await _bodies(reader)
    assert singles == [TOOL_ENTRY.component_id]


@pytest.mark.parametrize(
    "record",
    [
        b"no record",
        zlib.compress(b"\x00\x00\x00\x09short"),
        pack_bodies([b"a body"])[:-3],
    ],
)
async def test_a_damaged_record_is_not_used_and_is_replaced(record: bytes) -> None:
    engine = _Engine()
    engine.record = record
    reader, singles = engine.start()
    await reader.read()
    assert len(singles) == 2
    await reader.save_bodies()
    assert engine.record is not None and len(unpack_bodies(engine.record)) == 2


async def test_a_record_that_cannot_be_read_stops_no_catalog() -> None:
    engine = _Engine()
    engine.fails = True
    reader, singles = engine.start()
    assert len(await _bodies(reader)) == 2 and len(singles) == 2


def test_the_onboarding_keeps_the_bodies_after_its_pass() -> None:
    from arbora.fleet.onboarding_service import FleetOnboardingService

    engine = _Engine()
    reader, _ = engine.start()
    asyncio.run(_bodies(reader))
    service = FleetOnboardingService(
        onboarding=SimpleNamespace(release_recorder=None),  # type: ignore[arg-type]
        multiplexer=SimpleNamespace(fleet=SimpleNamespace(catalog_reader=reader)),
    )
    service._save_bodies()
    service._save_bodies()
    assert engine.writes == 1
