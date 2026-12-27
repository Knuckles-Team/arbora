"""What a call is about and how much came, in one line (ARBORA-ACP-R001.10.6).

An answer of arbora or of a connector is data for the model, often many lines of it. A person
reads the operation, the server and the number of rows. The answer itself stays in the card,
for the person who opens it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.access.call_words import INTENTS

__all__ = ["came_of", "title_of"]

_LONGEST = 160


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _asked(args: Mapping[str, Any]) -> str:
    """The operation with the server and the tool that it names, or the words of a search."""
    params = args.get("params")
    params = params if isinstance(params, Mapping) else {}
    op, server, tool = _text(args.get("op")), *map(_text, _named(params))
    if op == "fleet.call" and server:
        return f"{server} {tool}".strip()
    if op:
        return f"{op} {server}".strip()
    return _text(args.get("intent"))


def _named(params: Mapping[str, Any]) -> tuple[Any, Any]:
    return params.get("server"), params.get("tool")


def _about(name: str, args: Mapping[str, Any]) -> str:
    if name in INTENTS:
        said = _asked(args)
        return said if len(said) <= _LONGEST else f"{said[:_LONGEST]}..."
    if name == "run_command":
        return " ".join([str(args.get("command", "")), *(args.get("args") or ())])
    return str(args.get("path") or args.get("pattern") or "")


def title_of(name: str, args: Mapping[str, Any]) -> str:
    """The tool and what it was called for."""
    said = _about(name, args)
    return f"{name} {said}" if said else name


def came_of(name: str, rows: int | None) -> dict[str, str]:
    """How much an answer of arbora brought; nothing for a step in the folder."""
    if name not in INTENTS:
        return {}
    if rows is None:
        return {"came": "one answer"}
    return {"came": "1 row" if rows == 1 else f"{rows} rows"}
