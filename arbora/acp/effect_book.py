"""What a run did in the folder of a person, in the record of the run (ARBORA-ACP-R001.11.8).

An effect is on record before it is sent: without the record it does not start. An entry
has no content and no command, only the kind, the digest and the class of danger. The
folder label stands once, on the item of the run, so that it can be deleted. After a
break the record is the one source for what happened (ARBORA-ACP-R001.11.6).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol
from uuid import uuid4

from meristem.host_ports import ClientCapabilityRefused

from .dangers import READS_SECRETS

__all__ = [
    "UNKEPT",
    "EffectBook",
    "Entry",
    "Keep",
    "engine_keep",
    "reads_secrets",
    "states_of",
]

logger = logging.getLogger(__name__)


class Effect(Protocol):
    """What an entry tells about an effect; its content is not in it."""

    @property
    def method(self) -> str: ...

    @property
    def digest(self) -> str: ...

    @property
    def dangers(self) -> tuple[str, ...]: ...


EFFECT_KIND = "client_effect"
#: Writes one entry of one run, and raises when it is not written.
Keep = Callable[[str, dict[str, Any]], Awaitable[None]]
_KINDS: Mapping[str, str] = MappingProxyType(
    {
        "fs/read_text_file": "read",
        "fs/write_text_file": "write",
        "terminal/create": "command",
        "arbora/call": "call",
    }
)
#: What the end of an effect says to the person who comes back.
_STATES: Mapping[str, str] = MappingProxyType(
    {"done": "happened", "refused": "did not happen"}
)


@dataclass(frozen=True)
class Entry:
    """One effect that was sent."""

    id: str
    facts: Mapping[str, Any]

    @property
    def name(self) -> str:
        return f"{self.facts['kind']} {self.facts['digest'][7:19]}"


class EffectBook:
    """The entries of one session; ``keep`` is absent where no run record exists."""

    def __init__(
        self, keep: Keep | None = None, *, person: str = "", session: str = ""
    ) -> None:
        self._keep = keep
        self._person = person
        self._session = session
        #: The run that works now; the host names it when the run gets its client side.
        self.run_id = ""

    def _facts(self, effect: Effect, decision: str) -> dict[str, Any]:
        return {
            "person": self._person,
            "session": self._session,
            "kind": _KINDS[effect.method],
            "digest": effect.digest,
            "dangers": list(effect.dangers),
            "decision": decision,
        }

    async def _write(self, entry: Entry, result: str) -> None:
        if self._keep is None:
            return
        at_ms = int(time.time() * 1000)
        said = {"effect": entry.id, **entry.facts, "result": result, "at_ms": at_ms}
        await self._keep(self.run_id, said)

    async def not_sent(self, effect: Effect, decision: str) -> None:
        """An effect that a person or a rule refused; nothing happened."""
        entry = Entry(uuid4().hex, self._facts(effect, decision))
        await self.end(entry, "refused")

    async def begin(self, effect: Effect, decision: str) -> Entry:
        """Record the effect before it is sent, or refuse it."""
        entry = Entry(uuid4().hex, self._facts(effect, decision))
        try:
            await self._write(entry, "begun")
        except Exception:
            logger.warning("the effect %s has no record", entry.name, exc_info=True)
            raise ClientCapabilityRefused("not_recorded") from None
        return entry

    async def end(self, entry: Entry, result: str) -> bool:
        """Record how it ended; ``False`` when that could not be written."""
        try:
            await self._write(entry, result)
        except Exception:
            logger.warning("the end of %s has no record", entry.name, exc_info=True)
            return False
        return True


#: For a session without a run record, such as the one of a local backend.
UNKEPT = EffectBook()


def engine_keep(engine: Callable[[], Any]) -> Keep:
    """Write entries to the record of the run, and know that they are written."""
    from arbora.run_records import write_run_record

    async def keep(run_id: str, said: dict[str, Any]) -> None:
        if not run_id:
            raise RuntimeError("no run is bound to this effect")
        properties = {
            "run_id": run_id,
            "task_id": run_id,
            "event_type": EFFECT_KIND,
            "step": 0,
            "payload": json.dumps(said, sort_keys=True),
        }
        name = f"runevent:{run_id}:{said['effect']}:{said['result']}"
        if not await asyncio.to_thread(write_run_record, engine(), name, properties):
            raise RuntimeError("no engine takes the record")

    return keep


def reads_secrets(payload: str) -> bool:
    """Whether this step was sent and read a file with secrets, as far as names say."""
    told = json.loads(payload)
    sent = told["result"] != "refused"
    return sent and not READS_SECRETS.isdisjoint(told["dangers"])


def states_of(payloads: Iterable[str]) -> list[dict[str, str]]:
    """What became of each effect of a run, in the order in which they began."""
    told = sorted((json.loads(one) for one in payloads), key=lambda one: one["at_ms"])
    known: dict[str, dict[str, str]] = {}
    for one in told:
        fresh = {"kind": one["kind"], "digest": one["digest"], "state": "unknown"}
        entry = known.setdefault(one["effect"], fresh)
        entry["state"] = _STATES.get(one["result"], entry["state"])
    return list(known.values())
