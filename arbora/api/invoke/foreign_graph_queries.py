"""No Cypher text goes through arbora, in a foreign source either (ARBORA-OPS-R904.3).

The engine can keep a Cypher query as a foreign source, or take one inside the plan of a
query. Both hand a text that arbora can not judge to a database outside. A graph database is
reached through its connector, whose tools state their effect; another engine is read with UQL.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import Any

from arbora.security.operation_result import OpError

__all__ = ["foreign_query_refusal"]


def _each_pair(pairs: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    """Every pair by itself: of two equal names the engine may read either."""
    return [{name: value} for name, value in pairs]


def _in_text(text: str) -> Any:
    """What a JSON text holds, or nothing. Another text can hold no source."""
    if not text.lstrip().startswith(("{", "[")):
        return None
    try:
        return json.loads(text, object_pairs_hook=_each_pair)
    except (ValueError, RecursionError):
        return None  # the engine refuses it as well


def _inside(held: Any) -> Iterable[Any]:
    if isinstance(held, Mapping):
        return held.values()
    if isinstance(held, str):
        return (_in_text(held),)
    return held if isinstance(held, list | tuple) else ()


def _mappings(value: Any) -> Iterator[Mapping[str, Any]]:
    """Every mapping inside ``value``, at any depth and inside JSON texts."""
    waiting = [value]
    while waiting:
        held = waiting.pop()
        if isinstance(held, Mapping):
            yield held
        waiting.extend(_inside(held))


#: A plan in packed bytes names its steps by number too, so nobody can judge it here.
_PACKED_PLAN = "plan_msgpack"


def _states_cypher(engine: Any) -> bool:
    """Whether another engine is asked with Cypher, or its fields stand without names."""
    if isinstance(engine, Mapping):
        return engine.get("cypher") is not None
    return isinstance(engine, list | tuple)


def _not_judged(held: Mapping[str, Any]) -> str:
    """The part of ``held`` that hands an unjudged text to a database, or empty."""
    if _PACKED_PLAN in held:
        return _PACKED_PLAN
    if isinstance(held.get("Cypher"), Mapping | list | tuple):
        return "Cypher"
    return "RemoteEngine" if _states_cypher(held.get("RemoteEngine")) else ""


_NEXT_STEP = MappingProxyType(
    {
        "Cypher": "call the graph database through its connector with fleet.call",
        "RemoteEngine": "state the query of the other engine in `uql`",
        _PACKED_PLAN: "send the plan itself with eg.query.UnifiedQuery",
    }
)


_REASONS = MappingProxyType({_PACKED_PLAN: "packed_plan"})


def foreign_query_refusal(op_id: str, params: Any) -> OpError | None:
    """Why this engine call may not be sent, when it holds a Cypher text for elsewhere."""
    if not op_id.startswith(("eg.", "federation.")):
        return None
    kind = next(filter(None, map(_not_judged, _mappings(params))), "")
    if not kind:
        return None
    reason = _REASONS.get(kind, "foreign_cypher")
    details = {"reason": reason, "source": kind}
    return OpError("POLICY_DENIED", {**details, "next_step": _NEXT_STEP[kind]})
