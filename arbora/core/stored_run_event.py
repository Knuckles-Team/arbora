"""What arbora stores of a run event about a tool step (ARBORA-A2A-R022.5).

The run harness puts the arguments and the result of a tool step into its events. Another
system wrote the result, and an argument can be a secret, so the stored event has the names
of the arguments, the outcome and the size of the result. Events of the model and the end
of a run, with the run's own answer, are stored as they are.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from arbora.core.answer_json import answer_default
from arbora.core.call_secrets import hidden

__all__ = ["stored_event"]

#: What an approver reads for a value that is not shown (ARBORA-OPS-R918.18).
_NOT_SHOWN = "[NOT_SHOWN]"

#: The keys that hold what the called tool answered.
_ANSWERS = ("result", "output")
#: The harness's names for an error whose text comes from the called tool.
_TOOL_ERRORS = frozenset({"ToolCallFailed", "ToolCallRefused"})
#: A stable code; any other error text can hold words of the called system.
_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")


#: Arbora and its harness write these. A secret that equals such a word is no reason to
#: make the record of a run unreadable.
_OWN = frozenset(
    {"type", "run_id", "task_id", "step", "steps", "status", "sequence", "event_id"}
)


def _names_only(value: Any) -> Any:
    """The names of ``value`` without any of its values."""
    return (
        dict.fromkeys(value, _NOT_SHOWN) if isinstance(value, Mapping) else _NOT_SHOWN
    )


def stored_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """``event`` as it is written; the given event stays unchanged."""
    kept = _kept(event)
    groups = (
        name for name in ("result", "tool_step") if isinstance(kept.get(name), Mapping)
    )
    return {**_hidden(kept), **{name: _hidden(kept[name]) for name in groups}}


def _hidden(fields: Mapping[str, Any]) -> dict[str, Any]:
    """``fields`` without the secrets of the run; its own words stay."""
    return {
        name: value if name in _OWN else hidden(value) for name, value in fields.items()
    }


def _kept(event: Mapping[str, Any]) -> dict[str, Any]:
    if "arguments" not in event and "tool_step" not in event:
        return _without_tool_words(event)
    stored = _reduced(event)
    if isinstance(event.get("tool_step"), Mapping):
        stored["tool_step"] = _reduced(event["tool_step"])
    return stored


def _without_tool_words(event: Mapping[str, Any]) -> dict[str, Any]:
    """``event``; a run that a tool ended keeps the kind of the error and its code."""
    stored = dict(event)
    if "error" in event:
        stored["error"] = _run_error(event["error"])
    result = event.get("result")
    if isinstance(result, Mapping) and "error" in result:
        stored["result"] = {**result, "error": _run_error(result["error"])}
    return stored


def _run_error(error: Any) -> Any:
    kind, _, words = str(error).partition(": ")
    if kind not in _TOOL_ERRORS or _CODE.fullmatch(words):
        return error
    return kind


def _reduced(fields: Mapping[str, Any]) -> dict[str, Any]:
    reduced = dict(fields)
    if "arguments" in fields:
        reduced["arguments"] = _names_only(fields["arguments"])
    for key in _ANSWERS:
        if fields.get(key) is not None:
            reduced[key] = _size(fields[key])
    error = fields.get("error")
    if error is not None and not _CODE.fullmatch(str(error)):
        reduced["error"] = _size(error)
    return reduced


def _size(value: Any) -> dict[str, int] | str:
    try:
        text = (
            value
            if isinstance(value, str)
            else json.dumps(value, default=answer_default)
        )
    except (TypeError, ValueError, RecursionError):
        return _NOT_SHOWN  # it has no size as JSON, and an event never fails its run
    return {"size": len(text.encode(errors="replace"))}
