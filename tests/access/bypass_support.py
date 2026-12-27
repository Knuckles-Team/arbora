"""The two parts of the bypass for tests: what the host allows and what a person switched on."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from pathlib import Path

from arbora.access.bypass import (
    BYPASS_FILE,
    Allowance,
    read_bypass,
    remove_bypass,
    write_bypass,
)
from arbora.access.bypass_switch import EVERY_SESSION, BypassSwitch

DAY = 24 * 3_600_000
KEY = b"k" * 32


def read_as_test_owner(folder: Path, now_ms: int) -> Allowance | None:
    """The file as arbora reads it, with the user of this test in the place of root."""
    return read_bypass(folder, now_ms, owner=os.getuid())


class SwitchRows:
    """The engine's records of the switches: a version moves with each write."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], tuple[str, int]] = {}
        self.broken = False

    async def get(self, tenant: str, key: str) -> tuple[str, int]:
        if self.broken:
            raise ConnectionError("no engine")
        return self.rows.get((tenant, key), ("", 0))

    async def cas(self, tenant: str, key: str, version: int, text: str) -> bool:
        if self.rows.get((tenant, key), ("", 0))[1] != version:
            return False
        self.rows[tenant, key] = text, version + 1
        return True


def switch_in(
    folder: Path, clock: Callable[[], int], rows: SwitchRows | None = None
) -> BypassSwitch:
    rows = SwitchRows() if rows is None else rows
    return BypassSwitch(folder, rows, KEY, clock_ms=clock, read=read_as_test_owner)


def forbid(folder: Path) -> None:
    if folder.exists():
        folder.chmod(0o755)
    remove_bypass(folder)


def allow(folder: Path, now: int, *people: str, tenant: str = "tenant:one") -> None:
    """What ``arbora-identity bypass allow`` leaves on the host, for a day."""
    forbid(folder)
    allowed = Allowance(tenant, people, ("editor",), DAY, now, now + DAY)
    write_bypass(folder, allowed)
    (folder / BYPASS_FILE).chmod(0o444)
    folder.chmod(0o555)


def switched_on(
    switch: BypassSwitch, person: str, session: str = EVERY_SESSION, ms: int = DAY
) -> None:
    """The person's own part, as the page of arbora writes it."""
    allowed = switch.allowed("tenant:one", person)
    assert allowed is not None
    assert asyncio.run(switch.on(allowed, person, session, ms))
