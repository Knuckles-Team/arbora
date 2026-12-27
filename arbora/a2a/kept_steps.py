"""The steps of an ended run, read from its events (ARBORA-ACP-R001.11.15)."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["KeptStep", "as_lines", "read_steps", "steps_of"]

logger = logging.getLogger(__name__)

#: No run is read further than this; what is missing is said.
_MOST_EVENTS = 2_000


@dataclass
class KeptStep:
    """One call of a run as its history shows it."""

    id: str
    tool: str
    args: str
    result: str = ""
    #: ``unknown`` until its end is read: the run broke off, so nobody knows.
    state: str = "unknown"
    #: The call of the program that this one stands in, and its place there.
    parent: str = ""
    seq: int = 0
    #: How many rows the whole answer had, when it was a list.
    rows: int | None = None
    #: What the model said before it, since the step before.
    before: str = ""


def _data_of(record: Mapping[str, Any]) -> Mapping[str, Any]:
    parts = (record.get("message") or {}).get("parts") or ()
    data = parts[0].get("data") if parts else None
    return data if isinstance(data, Mapping) else {}


def _text_of(record: Mapping[str, Any]) -> str:
    """The words of the model in one event of the reply."""
    parts = record.get("artifact", {}).get("parts", ())
    return "".join(str(part.get("text", "")) for part in parts)


def _ended(data: Mapping[str, Any]) -> str:
    return str(data.get("state") or ("done" if data.get("ok") else "failed"))


def _begun(call_id: str, data: Mapping[str, Any], before: str) -> KeptStep:
    return KeptStep(
        call_id,
        str(data.get("toolName") or ""),
        str(data.get("args") or ""),
        parent=str(data.get("parentToolCallId") or ""),
        seq=int(data.get("seq") or 0),
        before=before,
    )


def _finish(step: KeptStep, data: Mapping[str, Any]) -> None:
    step.result, step.state = str(data.get("result") or ""), _ended(data)
    step.rows = data.get("rows")


def steps_of(records: Iterable[Mapping[str, Any]]) -> list[KeptStep]:
    """The calls in the order in which they began, with the words before each."""
    steps: dict[str, KeptStep] = {}
    said = ""
    for record in records:
        data, said = _data_of(record), said + _text_of(record)
        call_id, kind = str(data.get("toolCallId") or ""), data.get("type")
        if kind == "tool-call":
            steps[call_id], said = _begun(call_id, data, said), ""
        elif kind == "tool-result" and call_id in steps:
            _finish(steps[call_id], data)
    return list(steps.values())


async def read_steps(log: Any, item: Mapping[str, Any]) -> tuple[list[KeptStep], bool]:
    """The steps of the run of ``item``, and whether its events were all read."""
    records: list[Any] = []
    while len(records) < _MOST_EVENTS:
        after = int(records[-1]["event_seq"]) if records else 0
        try:
            found = await log.read(item, after)
        except Exception:
            logger.warning("the steps of an earlier run are unreadable", exc_info=True)
            return steps_of(records), False
        if not found:
            return steps_of(records), True
        records += found
    return steps_of(records), False


def _end_of(step: KeptStep) -> str:
    """How it ended; the reason of a refusal says whether the person said no."""
    named = step.state == "refused" and step.result.isidentifier()
    return f"{step.state} ({step.result})" if named else step.state


def as_lines(steps: Iterable[KeptStep]) -> list[str]:
    """One line for each step, for the model that goes on with the conversation."""
    return [f"- {step.tool} {step.args}: {_end_of(step)}" for step in steps]
