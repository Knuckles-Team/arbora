"""Which calls of a connector tool arbora may not approve by itself (ARBORA-FLEET-R103.7).

A connector can want a person to look at each call of a tool. And when it says that it did
not run a call, only the connector says so: with an approval of arbora the same call would
be repeated without anybody looking.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

__all__ = ["StandingRefusals"]

#: After so many different refused calls of one tool, each call of it waits for a person.
_CALLS = 20


def _key(arguments: Any) -> str:
    text = json.dumps(arguments or {}, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


class StandingRefusals:
    """What the connectors said since their present pack; the caller holds the lock."""

    __slots__ = ("_calls", "_tools")

    def __init__(self) -> None:
        self._tools: defaultdict[str, set[str]] = defaultdict(set)
        #: Digests of the arguments that were refused, by connector and tool.
        self._calls: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(
            lambda: defaultdict(set)
        )

    def refuse_tool(self, connector: str, tool: str) -> None:
        self._tools[connector].add(tool)

    def refuse_call(self, connector: str, tool: str, arguments: Any) -> None:
        refused = self._calls[connector][tool]
        refused.add(_key(arguments))
        if len(refused) > _CALLS:
            self.refuse_tool(connector, tool)
            refused.clear()

    def drop(self, connector: str) -> None:
        self._tools.pop(connector, None)
        self._calls.pop(connector, None)

    def refuses(self, connector: str, tool: str, arguments: Any) -> bool:
        whole = tool in self._tools.get(connector, ())
        return whole or _key(arguments) in self._calls.get(connector, {}).get(tool, ())
