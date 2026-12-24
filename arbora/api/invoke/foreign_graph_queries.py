"""No Cypher text goes through arbora, in a foreign source either (ARBORA-OPS-R904.3).

The engine can keep a Cypher query as a foreign source, or take one inside the plan of a
query. Both hand a text that arbora can not judge to a database outside. A graph database is
reached through its connector, whose tools state their effect; another engine is read with UQL.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import Any

from arbora.security.operation_result import OpError

__all__ = ["foreign_query_refusal"]


def _mappings(value: Any) -> Iterator[Mapping[str, Any]]:
    """Every mapping inside ``value``, at any depth, without recursion."""
    waiting = [value]
    while waiting:
        held = waiting.pop()
        if isinstance(held, Mapping):
            yield held
            waiting.extend(held.values())
        elif isinstance(held, list | tuple):
            waiting.extend(held)


def _source_with_cypher(held: Mapping[str, Any]) -> str:
    """The kind of foreign source that ``held`` states with a Cypher text, or empty."""
    graph, engine = held.get("Cypher"), held.get("RemoteEngine")
    if isinstance(graph, Mapping):
        return "Cypher"
    states = isinstance(engine, Mapping) and engine.get("cypher") is not None
    return "RemoteEngine" if states else ""


_NEXT_STEP = MappingProxyType(
    {
        "Cypher": "call the graph database through its connector with fleet.call",
        "RemoteEngine": "state the query of the other engine in `uql`",
    }
)


def foreign_query_refusal(op_id: str, params: Any) -> OpError | None:
    """Why this engine call may not be sent, when it holds a Cypher text for elsewhere."""
    if not op_id.startswith(("eg.", "federation.")):
        return None
    kind = next(filter(None, map(_source_with_cypher, _mappings(params))), "")
    if not kind:
        return None
    details = {"reason": "foreign_cypher", "source": kind}
    return OpError("POLICY_DENIED", {**details, "next_step": _NEXT_STEP[kind]})
