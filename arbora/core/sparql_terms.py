"""Read the typed terms of an engine SPARQL answer (ARBORA-OPS-R857.6).

The engine answers a ``Sparql`` read with ``vars`` and ``rows``; each cell is a term
``{kind, value, datatype, language}`` (``kind`` is ``iri``, ``bnode``, ``literal`` or
``triple``) or ``None`` for an unbound variable. The lexical form or IRI is
``term["value"]``: nothing here guesses a kind from the shape of a string.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["solutions", "term_text"]


def term_text(term: Any) -> str | None:
    """The lexical form or IRI of one result term, or ``None`` when unbound."""
    if term is None:
        return None
    if isinstance(term, Mapping) and isinstance(term.get("value"), str):
        return str(term["value"])
    raise ValueError("a SPARQL result cell is not a typed term")


def solutions(table: Mapping[str, Any]) -> list[dict[str, str]]:
    """Each solution row of ``table`` as ``{variable: value}``, unbound variables left out."""
    names = [str(name) for name in table.get("vars") or ()]
    return [
        {
            name: text
            for name, cell in zip(names, row, strict=False)
            if (text := term_text(cell)) is not None
        }
        for row in table.get("rows") or ()
    ]
