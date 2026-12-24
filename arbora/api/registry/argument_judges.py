"""Readers that find a removal in the arguments of an engine method (ARBORA-OPS-R867.13).

Each answers the name of the removal, or empty. Arguments that a reader cannot judge count
as a removal, and so does every value that it does not know.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

import msgpack

__all__ = [
    "UNREADABLE",
    "batch",
    "chosen",
    "empty",
    "first_of",
    "graph_batches",
    "inner",
    "listed",
    "update",
]

#: The name of a removal in arguments that can not be judged.
UNREADABLE = "unreadable"

Judge = Callable[[Mapping[str, Any]], str]


def _at(params: Any, path: str) -> Any:
    """The value at a dotted path; ``None`` where a part of the way is missing."""
    held = params
    for name in path.split("."):
        held = held.get(name) if isinstance(held, Mapping) else None
    return held


def chosen(path: str, *plain: Any) -> Judge:
    """A removal unless the value is one of ``plain``. ``False`` is not zero here."""

    def judge(params: Mapping[str, Any]) -> str:
        value = _at(params, path)
        known = any(value is one or _same_text(value, one) for one in plain)
        return "" if known else f"{path}={value}"[:64]

    return judge


def _same_text(value: Any, known: Any) -> bool:
    return isinstance(value, str) and value == known


def empty(path: str, *removing: str) -> Judge:
    """A removal when the value is one of ``removing``, or, without them, not empty."""

    def judge(params: Mapping[str, Any]) -> str:
        value = _at(params, path)
        found = value in removing if removing else bool(value)
        return f"{path}={value}"[:64] if found else ""

    return judge


def listed(path: str, field: str, removing: str) -> Judge:
    """A removal when one item of the list at ``path`` has this value in ``field``."""

    def judge(params: Mapping[str, Any]) -> str:
        items = _at(params, path) or []
        if not isinstance(items, list | tuple):
            return UNREADABLE
        found = any(_at(item, field) == removing for item in items)
        return f"{path}.{field}={removing}" if found else ""

    return judge


def first_of(*judges: Judge) -> Judge:
    """The first removal that one of the readers finds."""

    def judge(params: Mapping[str, Any]) -> str:
        return next(filter(None, (one(params) for one in judges)), "")

    return judge


def inner(plain: str) -> Judge:
    """A removal unless the inner action is one of the ``plain`` names."""
    known = frozenset(plain.split())

    def judge(params: Mapping[str, Any]) -> str:
        body = _at(params, "op")
        names = body if isinstance(body, Mapping) else {}
        given = [names[tag] for tag in ("op", "operation") if tag in names]
        if len(given) != 1 or not isinstance(given[0], str):
            return UNREADABLE
        return "" if given[0] in known else given[0][:64]

    return judge


#: ``upsert_edge`` puts one edge in the place of every parallel edge.
_ADDING = frozenset(
    {"add_node", "upsert_node", "add_edge", "add_embedding", "declare_embedding_space"}
)


def _unpacked(packed: Any) -> Any:
    try:
        return msgpack.unpackb(bytes(packed), raw=False)
    except (ValueError, TypeError, msgpack.exceptions.UnpackException):
        return None


def _batch_removal(packed: Any) -> str:
    operations = _unpacked(packed)
    if not isinstance(operations, list):
        return UNREADABLE
    named = (_at(operation, "op") for operation in operations)
    return next((str(name)[:64] for name in named if name not in _ADDING), "")


def batch(params: Mapping[str, Any]) -> str:
    """The first operation of a packed batch that does more than add or set."""
    return _batch_removal(params.get("operations_msgpack"))


def graph_batches(params: Mapping[str, Any]) -> str:
    """The same for several graphs: each has its own batch, packed again."""
    batches = _unpacked(params.get("batches_msgpack"))
    if not isinstance(batches, list):
        return UNREADABLE
    return next(filter(None, map(_pair_removal, batches)), "")


def _pair_removal(pair: Any) -> str:
    if not isinstance(pair, list) or len(pair) != 2:
        return UNREADABLE
    return _batch_removal(pair[1])


_SPARQL_SKIPPED = re.compile(
    r"""<[^<>"{}|^`\\\s]*>            # an address
    |\"\"\"(?:"{0,2}(?:[^"\\]|\\.))*+\"\"\"
    |'''(?:'{0,2}(?:[^'\\]|\\.))*+'''
    |"(?:[^"\\\r\n]|\\.)*+"
    |'(?:[^'\\\r\n]|\\.)*+'
    |\#[^\r\n]*                       # a comment
    |[?$]\w+                          # a variable
    |[\w.-]*:[\w.:%-]*                # a prefixed name
    """,
    re.VERBOSE | re.DOTALL,
)
#: A quote that ends nowhere, or a letter written as its number.
_SPARQL_UNREADABLE = re.compile(r"""["']|\\[uU]""")
_SPARQL_WORD = re.compile(r"\w+")
#: ``COPY`` and ``MOVE`` empty their target graph first.
_SPARQL_REMOVES = frozenset({"DELETE", "CLEAR", "DROP", "COPY", "MOVE"})
_SPARQL_ADDS = frozenset({"INSERT", "LOAD", "ADD", "CREATE"})


def _update_removal(text: str) -> str:
    """The first removing keyword of a SPARQL update, or empty."""
    left = _SPARQL_SKIPPED.sub(" ", text)
    words = [word.upper() for word in _SPARQL_WORD.findall(left)]
    found = [word for word in words if word in _SPARQL_REMOVES]
    if found:
        return found[0]
    judged = _SPARQL_UNREADABLE.search(left) is None and _SPARQL_ADDS & set(words)
    return "" if judged else UNREADABLE


def _graph_write_removal(text: str) -> str:
    """The mode of a graph write that does not only add, or empty."""
    try:
        mode = json.loads(text)["mode"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return UNREADABLE
    return "" if mode == "merge" else str(mode)[:64]


def update(params: Mapping[str, Any]) -> str:
    """The removal in the text of ``ApplyMutation``: a SPARQL update or a graph write."""
    text = params.get("query")
    if not isinstance(text, str):
        return UNREADABLE
    writes_graph = params.get("event_type") == "rdf_graph_write"
    return _graph_write_removal(text) if writes_graph else _update_removal(text)
