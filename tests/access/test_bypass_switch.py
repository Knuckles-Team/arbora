"""What a person switched on, and what makes such a record count for nothing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.bypass_switch import MOST_SESSIONS, BypassSwitch
from arbora.api.ops.approval_ports import ProcessSwitches
from tests.access.bypass_support import (
    DAY,
    SwitchRows,
    allow,
    forbid,
    read_as_test_owner,
    switch_in,
    switched_on,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29.1")

NOW, TENANT, ED, EVA = 1_800_000_000_000, "tenant:one", "person:ed", "person:eva"
KEPT = (TENANT, f"switch:{ED}")


@pytest.fixture
def host(tmp_path: Path) -> Any:
    folder, rows = tmp_path / "bypass", SwitchRows()
    allow(folder, NOW, ED, EVA)
    clock = SimpleNamespace(now=NOW)
    switch = switch_in(folder, lambda: clock.now, rows)
    yield SimpleNamespace(folder=folder, rows=rows, clock=clock, switch=switch)
    forbid(folder)


def _covers(host: Any, session: str = "s1", person: str = ED) -> bool:
    return asyncio.run(host.switch.covering(TENANT, person, session)) is not None


def test_the_permission_of_the_host_switches_nothing_on(host: Any) -> None:
    assert host.switch.allowed(TENANT, ED) is not None
    assert not _covers(host)


def test_a_session_covers_itself_and_all_sessions_cover_each(host: Any) -> None:
    switched_on(host.switch, ED, "s1")
    assert _covers(host, "s1")
    assert not _covers(host, "s2") and not _covers(host, "")
    assert not _covers(host, "s1", EVA)
    switched_on(host.switch, EVA)
    assert _covers(host, "s2", EVA) and _covers(host, "", EVA)
    assert not _covers(host, "s2", ED)


def test_it_ends_by_itself_at_the_end_that_was_named(host: Any) -> None:
    switched_on(host.switch, ED, "s1", 60_000)
    host.clock.now += 59_999
    assert _covers(host)
    host.clock.now += 1
    assert not _covers(host)


def test_nobody_gets_more_time_than_the_host_allows(host: Any) -> None:
    host.clock.now += DAY - 1000
    switched_on(host.switch, ED, "", 30 * DAY)
    [one] = asyncio.run(host.switch.standing(TENANT, ED))
    assert one.until_ms == NOW + DAY


def test_off_ends_one_session_or_everything(host: Any) -> None:
    for session in ("s1", "s2"):
        switched_on(host.switch, ED, session)
    assert asyncio.run(host.switch.off(TENANT, ED, "s1"))
    assert not _covers(host, "s1") and _covers(host, "s2")
    assert asyncio.run(host.switch.off(TENANT, ED, ""))
    assert not _covers(host, "s2")
    # A switch for all sessions covers this one too, so it ends with it.
    switched_on(host.switch, ED)
    assert asyncio.run(host.switch.off(TENANT, ED, "s1"))
    assert not _covers(host, "s1")


def _foreign_text(host: Any) -> None:
    text, version = host.rows.rows[KEPT]
    row = json.loads(text)
    row["switches"][0]["until"] += DAY
    host.rows.rows[KEPT] = json.dumps(row), version


def _of_another_person(host: Any) -> None:
    host.rows.rows[TENANT, f"switch:{EVA}"] = host.rows.rows.pop(KEPT)


def _old_one_again(host: Any) -> None:
    text, version = host.rows.rows[KEPT]
    host.rows.rows[KEPT] = text, version + 1


def _no_text(host: Any) -> None:
    host.rows.rows[KEPT] = "[", host.rows.rows[KEPT][1]


def _another_key(host: Any) -> None:
    host.switch = BypassSwitch(
        host.folder,
        host.rows,
        b"x" * 32,
        clock_ms=lambda: NOW,
        read=read_as_test_owner,
    )


def _no_engine(host: Any) -> None:
    host.rows.broken = True


@pytest.mark.parametrize(
    "change",
    [
        _foreign_text,
        _of_another_person,
        _old_one_again,
        _no_text,
        _another_key,
        _no_engine,
    ],
)
def test_a_record_that_arbora_did_not_write_is_off(host: Any, change: Any) -> None:
    switched_on(host.switch, ED)
    assert _covers(host)
    change(host)
    assert not _covers(host) and not _covers(host, person=EVA)


def test_the_switch_ends_with_the_permission_of_the_host(host: Any) -> None:
    switched_on(host.switch, ED)
    forbid(host.folder)
    assert not _covers(host)
    # The next permission is another one: what stood under the first does not come back.
    host.clock.now += 1
    allow(host.folder, host.clock.now, ED)
    assert not _covers(host)
    switched_on(host.switch, ED)
    assert _covers(host)
    allow(host.folder, host.clock.now, EVA)
    assert not _covers(host)


def test_two_changes_at_once_do_not_both_count(host: Any) -> None:
    allowed = host.switch.allowed(TENANT, ED)

    async def both() -> list[bool]:
        read = host.rows.get
        gate = asyncio.Barrier(2)

        async def together(tenant: str, key: str) -> tuple[str, int]:
            found: tuple[str, int] = await read(tenant, key)
            await gate.wait()
            return found

        host.rows.get = together
        made = await asyncio.gather(
            *(host.switch.on(allowed, ED, one, DAY) for one in ("s1", "s2"))
        )
        host.rows.get = read
        return list(made)

    assert sorted(asyncio.run(both())) == [False, True]


def test_off_wins_over_somebody_who_writes_at_the_same_moment(host: Any) -> None:
    switched_on(host.switch, ED, "s1")
    write, left = host.rows.cas, [True, True]

    async def busy(tenant: str, key: str, version: int, text: str) -> bool:
        if left:
            left.pop()
            return False
        done: bool = await write(tenant, key, version, text)
        return done

    host.rows.cas = busy
    assert asyncio.run(host.switch.off(TENANT, ED, ""))
    assert not _covers(host)


def test_the_oldest_session_goes_when_there_are_too_many(host: Any) -> None:
    for count in range(MOST_SESSIONS + 1):
        host.clock.now += 1
        switched_on(host.switch, ED, f"s{count}")
    assert not _covers(host, "s0")
    assert _covers(host, "s1") and _covers(host, f"s{MOST_SESSIONS}")


def test_the_record_is_read_as_the_octets_that_the_engine_returns() -> None:
    """What was written comes back, although the engine knows no text."""
    held: dict[str, tuple[bytes, int]] = {}

    def send_of(_tenant: str) -> Any:
        async def send(method: str, params: Any, _key: str | None = None) -> Any:
            value, version = held.get(params["key"], (b"", 0))
            if method == "KvGet":
                return {"value": list(value), "version": version}
            swapped = params["expected_version"] == version
            if swapped:
                held[params["key"]] = bytes(params["new"]), version + 1
            return {"swapped": swapped, "version": version + swapped}

        return send

    async def round_trip() -> None:
        records = ProcessSwitches(send_of)
        assert await records.get("t1", "k") == ("", 0)
        assert await records.cas("t1", "k", 0, '{"a": "ä"}')
        assert await records.get("t1", "k") == ('{"a": "ä"}', 1)
        assert not await records.cas("t1", "k", 0, "other")

    asyncio.run(round_trip())


def test_off_also_ends_what_another_arbora_wrote(host: Any) -> None:
    """Nobody can read it here, so it goes; the other arbora then finds nothing."""
    there = BypassSwitch(
        host.folder, host.rows, b"z" * 32, clock_ms=lambda: NOW, read=read_as_test_owner
    )
    switched_on(there, ED)
    assert not _covers(host) and asyncio.run(there.standing(TENANT, ED))
    assert asyncio.run(host.switch.off(TENANT, ED, ""))
    assert asyncio.run(there.standing(TENANT, ED)) == ()
