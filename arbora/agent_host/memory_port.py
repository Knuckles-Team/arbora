"""The memory of a run: recalled before its first request, kept after its end.

Both steps read and write through served operations in the session of the run, so its
person, its tenant and its agent come from there and never from a text (ARBORA-FLEET-R170.6,
ARBORA-FLEET-R170.7). A run that can not remember goes on and says why.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from meristem.host_ports import PartRefused, PartUnavailable, Recollection, RunEnding

from arbora.api.domain.agent_host.host_port_adapters import RunCall
from arbora.api.domain.agent_host.missing_part import kind_of_code
from arbora.api.ops.memories import RECALL_OP, RECORD_OP
from arbora.core.run_sources import current_sources

__all__ = ["MemoryOfRuns"]

_MOST_WORDS = 16_384


def _missing(answer: Mapping[str, Any]) -> PartRefused | PartUnavailable:
    """Why there is no memory, in the words that the operation has for the person."""
    code = str(answer.get("refusal_code") or "UNAVAILABLE")
    told = answer.get("payload") or {}
    said = str(told.get("next_step") or told.get("reason") or code)
    faults = {"fault", "unknown_end"}
    return (PartUnavailable if kind_of_code(code) in faults else PartRefused)(said)


def _is_first(owner: Any) -> bool:
    """Whether no other run started this one."""
    return getattr(owner, "root_run", "") in {"", getattr(owner, "run_id", "")}


def _reads_a_notice(request: Any, owner: Any) -> bool:
    """Whether a person reads the answer of this run as it is."""
    return _is_first(owner) and request.response_format == "text"


def _recollection(said: Mapping[str, Any]) -> Recollection:
    """The memories as lines of data, and their ids for the record of the run."""
    found = said["memories"]
    record: dict[str, Any] = {"memories": [entry["memory_id"] for entry in found]}
    if said.get("off"):
        record["off"] = said["off"]
    lines = (json.dumps(entry, ensure_ascii=False) for entry in found)
    return Recollection("\n".join(lines), record)


@dataclass(frozen=True, slots=True)
class MemoryOfRuns:
    """The port ``run_memory`` of the harness."""

    call: RunCall
    #: The run that works here.
    running: Callable[[], Any]
    #: The folder of a person that a run works in, or ``None``.
    folder_of: Callable[[Any], Any]
    #: The earlier talk of the conversation, or ``None``.
    earlier: Callable[[Any], Any]

    async def recall(self, request: Any) -> Recollection | None:
        """The nearest memories, each with its author and its time."""
        owner, words = self.running(), str(request.task or "").strip()[:_MOST_WORDS]
        held = current_sources()
        if held is not None:
            held.folder = self.folder_of(owner)
        if not words:
            return None
        answer = await self.call(RECALL_OP, {"request": words}, owner.run_id)
        if answer.get("outcome") != "answered":
            raise _missing(answer)
        said = answer["payload"]["value"]
        if held is not None and _reads_a_notice(request, owner):
            held.notice = str(said.get("notice") or "")
        return _recollection(said)

    async def _unfit(self, request: Any, owner: Any, ending: RunEnding) -> str:
        """What about the run itself speaks against a memory of its result."""
        if ending.status != "completed":
            return "the run did not complete"
        if not _is_first(owner):
            return "another run asked for this one"
        if self.folder_of(owner) is not None or request.attachments:
            return "the run worked with files"
        if await self.earlier(request):
            return "the conversation has earlier parts"
        return ""

    async def keep(self, request: Any, ending: RunEnding) -> Mapping[str, Any]:
        """The short result of a finished run, or why none is kept."""
        owner = self.running()
        unfit = await self._unfit(request, owner, ending)
        held = current_sources()
        if held is not None and ending.status != "completed":
            held.notice = ""  # nobody reads it below an answer that does not come
        kept = {
            "request": str(request.task or "")[:_MOST_WORDS],
            "result": str(ending.output or ""),
            "unfit": unfit,
        }
        answer = await self.call(RECORD_OP, kept, owner.run_id)
        if answer.get("outcome") != "answered":
            raise _missing(answer)
        return dict(answer["payload"]["value"])
