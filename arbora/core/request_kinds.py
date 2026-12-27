"""Which calls hand a statement or a request to the system behind a tool (ARBORA-OPS-R867.6).

This names what may be left to the connector, so it lists what is known and leaves out all
else: a tool of another kind, or one that also takes a program, is none of them.
"""

from __future__ import annotations

import re
from typing import Any

from arbora.core.call_texts import plain, told_by
from arbora.core.tool_words import runs_code, statements_of

__all__ = ["is_statement_or_request"]

#: Arguments that can hold a program or a command for a machine.
_PROGRAMS = frozenset(
    "code script scripts command commands cmd program shell playbook job args argv stdin "
    "entrypoint executable macro function lambda".split()
)
#: How a tool is called that sends any request to its system.
_RAW = re.compile(r"(?:api|https?|rest|raw|send)request|requestraw")
_METHODS = frozenset({"method", "verb", "httpmethod", "requestmethod"})
_ADDRESSES = frozenset({"path", "url", "uri", "endpoint", "route"})


def is_statement_or_request(tool: str, arguments: Any) -> bool:
    """Whether the call is a database statement, a GraphQL request or a raw request."""
    keys = _keys(arguments)
    if runs_code(tool, arguments) or not keys.isdisjoint(_PROGRAMS):
        return False
    return any(
        (
            _is_statement(tool, arguments),
            "graphql" in plain(tool) and "query" in keys,
            bool(_RAW.search(plain(tool))) and _names_a_request(keys),
        )
    )


def _is_statement(tool: str, arguments: Any) -> bool:
    found = statements_of(tool, arguments)
    return bool(found) and all(found)


def _names_a_request(keys: frozenset[str]) -> bool:
    return not (keys.isdisjoint(_METHODS) or keys.isdisjoint(_ADDRESSES))


def _keys(arguments: Any) -> frozenset[str]:
    """The names of the arguments at any depth."""
    told = list(told_by(arguments, everything=True))
    inner = {name for one in told for name in one.above}
    return frozenset(inner | {one.key for one in told})
