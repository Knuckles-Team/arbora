"""Removals that the name of an engine operation does not say (ARBORA-OPS-R867.13).

Some engine methods remove data or not, depending on their arguments: a batch, a SPARQL
update, a method with an inner action. :func:`removal_in` names the removal, and such a
call is then judged like a method that always removes something. The GraphQL method only
reads through arbora: :func:`graphql_change` finds the change that is refused.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from arbora.api.registry.argument_judges import UNREADABLE
from arbora.api.registry.closed_forms import reads_only
from arbora.api.registry.engine_changes import ENGINE_CHANGES, judged_removal

__all__ = [
    "GRAPHQL",
    "engine_class",
    "graphql_change",
    "may_remove",
    "milder_way",
    "removal_class",
    "removal_in",
]


def _method(op_id: str) -> str:
    """The engine method of a generic engine operation, or empty."""
    return op_id.rpartition(".")[2] if op_id.startswith("eg.") else ""


def may_remove(op_id: str) -> bool:
    """Whether the arguments of this operation decide if it removes something."""
    known = ENGINE_CHANGES.get(_method(op_id))
    return known is not None and known.judge is not None


def removal_in(op_id: str, params: Any) -> str:
    """The removal that this call hides, or empty."""
    if not may_remove(op_id):
        return ""
    if not isinstance(params, Mapping):
        return UNREADABLE
    return judged_removal(_method(op_id), params)


def milder_way(op_id: str) -> dict[str, str]:
    """What the preview of a removal says about an operation that loses nothing."""
    known = ENGINE_CHANGES.get(_method(op_id))
    return {"instead": known.instead} if known and known.instead else {}


def removal_class(op_id: str) -> str:
    """The action class of such a call: an insert with the same method is another one."""
    return f"{op_id}:removal"


def engine_class(op_id: str, params: Any) -> str:
    """The action class of a call that is no connector call."""
    return removal_class(op_id) if removal_in(op_id, params) else op_id


GRAPHQL = "eg.query.GraphQl"
#: What to call in the place of each GraphQL change.
_INSTEAD = MappingProxyType(
    {
        "createNode": "eg.graph.CreateNodeIfAbsent",
        "updateNode": "eg.graph.CompareAndSetNodeFields",
        "deleteNode": "eg.graph.RemoveNode",
        "addEdge": "eg.graph.AddEdge",
        "removeEdge": "eg.graph.RemoveEdge",
    }
)
_GRAPHQL_NAME = re.compile(r"\w+")


def graphql_change(params: Any) -> str:
    """The operation to call in place of a GraphQL request that does not only read."""
    text = params.get("query") if isinstance(params, Mapping) else None
    if not isinstance(text, str):
        return UNREADABLE
    if reads_only(text):
        return ""
    named = [_INSTEAD[name] for name in _GRAPHQL_NAME.findall(text) if name in _INSTEAD]
    return ", ".join(dict.fromkeys(named)) or "an operation of eg.graph"
