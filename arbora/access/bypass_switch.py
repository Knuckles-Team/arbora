"""What a person switched on inside what the host allows (ARBORA-OPS-R918.29.1).

The host allows the mode in a file of root. The person switches it on at arbora's own page,
for one session or for all of them, and ends it anywhere. That part is one record for each
person in the engine. Arbora marks it with a key of its own, over the content and the
version, so neither another writer nor an old record that comes back counts. Whatever can
not be read or does not fit is off.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from arbora.access.bypass import Allowance, read_bypass

__all__ = ["EVERY_SESSION", "MOST_SESSIONS", "BypassSwitch", "Switch", "SwitchRecords"]

logger = logging.getLogger(__name__)
#: The switch holds for all sessions of the person.
EVERY_SESSION = ""
#: So many switches one person can have at a time.
MOST_SESSIONS = 20
#: How often switching off tries again when somebody else writes at the same moment.
_TRIES = 8


@dataclass(frozen=True, slots=True)
class Switch:
    """One switching on: for a session, or for :data:`EVERY_SESSION`."""

    tenant: str
    person: str
    session: str
    since_ms: int
    until_ms: int

    def covers(self, session: str) -> bool:
        return self.session in (EVERY_SESSION, session)


class SwitchRecords(Protocol):
    """Versioned texts that only arbora's process writes, by tenant and key."""

    async def get(self, tenant: str, key: str) -> tuple[str, int]:
        """The text and its version; an empty text and the version for a first write."""
        ...

    async def cas(self, tenant: str, key: str, version: int, text: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class _Kept:
    """The record of one person as it was read, with the version for the next write."""

    switches: tuple[Switch, ...]
    version: int
    #: Something stands there that this arbora did not write under this permission.
    foreign: bool = False


class BypassSwitch:
    """Reads and writes the switches of the people whom the host allows the mode."""

    def __init__(
        self,
        folder: Path,
        records: SwitchRecords,
        key: bytes,
        *,
        clock_ms: Callable[[], int] = lambda: int(time.time() * 1000),
        read: Callable[[Path, int], Allowance | None] = read_bypass,
    ) -> None:
        self._folder, self._records = folder, records
        self._key = hmac.digest(key, b"arbora bypass switch", "sha256")
        self._clock_ms, self._read = clock_ms, read

    def allowance_of_host(self) -> Allowance | None:
        """What the host allows at this moment; nothing is kept."""
        return self._read(self._folder, self._clock_ms())

    def allowance(self, tenant: str) -> Allowance | None:
        """The same for ``tenant``."""
        found = self.allowance_of_host()
        return found if found is not None and found.tenant == tenant else None

    def allowed(self, tenant: str, person: str) -> Allowance | None:
        found = self.allowance(tenant)
        return found if found is not None and person in found.people else None

    async def standing(self, tenant: str, person: str) -> tuple[Switch, ...]:
        """What is on for ``person`` now, the oldest first; empty when it can not be read."""
        allowed = self.allowed(tenant, person)
        if allowed is None:
            return ()
        try:
            return (await self._kept(allowed, person)).switches
        except Exception:
            logger.warning("a switch of the bypass can not be read", exc_info=True)
            return ()

    async def covering(self, tenant: str, person: str, session: str) -> Switch | None:
        """The oldest switch that covers ``session`` now."""
        found = await self.standing(tenant, person)
        return next((one for one in found if one.covers(session)), None)

    async def on(self, allowed: Allowance, person: str, session: str, ms: int) -> bool:
        """Switch it on for ``ms`` at most; false when somebody changed it meanwhile.

        The end of the permission of the host ends it too.
        """
        now = self._clock_ms()
        kept = await self._kept(allowed, person)
        others = [one for one in kept.switches if one.session != session]
        ends = min(now + min(ms, allowed.longest_ms), allowed.until_ms)
        fresh = Switch(allowed.tenant, person, session, now, ends)
        switches = (*others[-(MOST_SESSIONS - 1) :], fresh)
        return await self._write(allowed, person, _Kept(switches, kept.version))

    async def off(self, tenant: str, person: str, session: str) -> bool:
        """End what covers ``session``, or everything; false when it was not written.

        A switch for all sessions covers the one session too, so it ends with it. What
        another arbora wrote there is ended as well, because nobody can read it here.
        """
        for _ in range(_TRIES):
            allowed = self.allowed(tenant, person)
            if allowed is None:
                return True
            kept = await self._kept(allowed, person)
            left = tuple(
                one
                for one in kept.switches
                if session != EVERY_SESSION and not one.covers(session)
            )
            if left == kept.switches and not kept.foreign:
                return True
            if await self._write(allowed, person, _Kept(left, kept.version)):
                return True
        return False

    async def _kept(self, allowed: Allowance, person: str) -> _Kept:
        """The live switches that arbora itself wrote under this permission."""
        text, version = await self._records.get(allowed.tenant, _key(person))
        row = _object(text)
        mark = str(row.pop("mark", ""))
        if not hmac.compare_digest(mark, self._mark(allowed, person, version, row)):
            return _Kept((), version, foreign=bool(row))
        now = self._clock_ms()
        found = (
            Switch(allowed.tenant, person, one["session"], one["since"], one["until"])
            for one in row["switches"]
        )
        live = [one for one in found if one.since_ms <= now < one.until_ms]
        return _Kept(tuple(sorted(live, key=lambda one: one.since_ms)), version)

    async def _write(self, allowed: Allowance, person: str, kept: _Kept) -> bool:
        rows = [
            {"session": one.session, "since": one.since_ms, "until": one.until_ms}
            for one in kept.switches
        ]
        row: dict[str, Any] = {"switches": rows}
        row["mark"] = self._mark(allowed, person, kept.version + 1, row)
        text = json.dumps(row, sort_keys=True)
        return await self._records.cas(allowed.tenant, _key(person), kept.version, text)

    def _mark(
        self, allowed: Allowance, person: str, version: int, row: Mapping[str, Any]
    ) -> str:
        """The mark names the person, the version and the permission of the host."""
        said = [asdict(allowed), person, version, row]
        text = json.dumps(said, sort_keys=True).encode()
        return hmac.new(self._key, text, hashlib.sha256).hexdigest()


def _key(person: str) -> str:
    return f"switch:{person}"


def _object(text: str) -> dict[str, Any]:
    try:
        row = json.loads(text)
    except ValueError:
        return {}
    return row if isinstance(row, dict) else {}
