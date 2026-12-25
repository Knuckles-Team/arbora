"""How many arbora processes share the places of a model (ARBORA-CAPACITY-R752.3).

The operator declares the number with ``ARBORA_REPLICAS``. Each process takes its part of a
model's places. A process also signs in with the engine from time to time, so the health
report can say that another number of processes is alive than the declared one.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

__all__ = ["HEALTH_PROBE", "NAMESPACE", "LiveProcesses", "require_places"]

NAMESPACE = "model.process"
HEALTH_PROBE = "model_processes"
#: How often a process says that it is alive.
SIGN_IN_S = 30.0
#: A process that said nothing for this long does not count any more.
SILENT_S = 100.0
#: More processes than this are not counted one by one.
_PAGE = 200
_FAILURES = (OSError, RuntimeError, LookupError, TypeError, ValueError)
_LOG = logging.getLogger(__name__)

Send = Callable[[str, dict[str, Any], str], Awaitable[Any]]


def require_places(places: Mapping[str, int], processes: int) -> None:
    """Refuse the start when a model has fewer places than arbora has processes.

    Each process keeps one place at least, so the model would get more requests at the
    same time than its operator allows.
    """
    short = sorted(name for name, most in places.items() if most < processes)
    if short:
        raise ValueError(
            f"ARBORA_REPLICAS is {processes}, and these models have fewer places: "
            f"{', '.join(short)}. Raise ceiling in the capacity section of the model's "
            "registry entry, or run fewer processes"
        )


def _record(value: Any) -> Mapping[str, Any]:
    raw = bytes(value) if isinstance(value, (list, tuple, bytes, bytearray)) else b"{}"
    record = json.loads(raw)
    return record if isinstance(record, Mapping) else {}


class LiveProcesses:
    """The processes of arbora that signed in lately, for the health report."""

    name = HEALTH_PROBE

    def __init__(
        self,
        send: Send,
        tenant: Callable[[], str],
        declared: int,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._send, self._tenant, self._clock = send, tenant, clock
        self._name = uuid.uuid4().hex
        self._task: asyncio.Future[None] | None = None
        self.declared = declared
        self.live: int | None = None

    async def sign_in(self) -> None:
        """Say that this process is alive, and count the others."""
        value = json.dumps({"at": self._clock()}).encode()
        await self._send(
            "KvPut", self._address(key=self._name, value=value), self._tenant()
        )
        page: Any = await self._send(
            "KvScan", self._address(prefix="", limit=_PAGE), self._tenant()
        )
        entries = getattr(page, "payload", page)["entries"]
        ages = {
            str(row["key"]): self._clock() - float(_record(row["value"]).get("at", 0))
            for row in entries
        }
        self.live = sum(age <= SILENT_S for age in ages.values())
        for name in (name for name, age in ages.items() if age > SILENT_S):
            await self._send("KvDelete", self._address(key=name), self._tenant())

    def _address(self, **fields: Any) -> dict[str, Any]:
        return {"namespace": NAMESPACE, "shared": False, **fields}

    async def _run(self) -> None:
        while True:
            try:
                await self.sign_in()
            except _FAILURES:  # the number is unknown until the next round
                self.live = None
                _LOG.warning("the arbora processes could not be counted", exc_info=True)
            await asyncio.sleep(SIGN_IN_S)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._run())

    def probe(self, _session: object = None) -> dict[str, object]:
        """For the health report: the declared number, the live one and what differs."""
        same = self.live in (None, self.declared)
        detail: dict[str, object] = {"declared": self.declared, "live": self.live}
        if not same:
            reason = (
                "ARBORA_REPLICAS differs from the number of live processes, so the "
                "places of the models are divided wrongly"
            )
            return {
                "name": HEALTH_PROBE,
                "status": "degraded",
                "reason": reason,
                "detail": detail,
            }
        return {"name": HEALTH_PROBE, "status": "ok", "detail": detail}
