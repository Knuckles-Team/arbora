"""What was found for one request before the first model request (ARBORA-FLEET-R170.2).

Everything here is content of others: titles, descriptions and schemas. It stands with the
request as data and never with the instructions. The record of the look holds ids only.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from arbora.core.answer_json import answer_default
from arbora.ecosystem.brief import tokens_of

__all__ = ["Look", "rendered", "within"]


@dataclass(frozen=True, slots=True)
class Look:
    """What fits one request, best first."""

    #: ``{id, title}`` of the use cases that answer it.
    use_cases: Sequence[Mapping[str, Any]] = ()
    #: ``{id}`` of the agents that speak of it.
    agents: Sequence[Mapping[str, Any]] = ()
    #: ``{server, tool, description, input_schema}`` of connector tools.
    tools: Sequence[Mapping[str, Any]] = ()
    #: ``{op, verb, summary, params_schema}`` of operations.
    operations: Sequence[Mapping[str, Any]] = ()
    #: Why these agents and use cases, in one sentence of arbora.
    reason: str = ""
    #: The parts that did not answer, and why.
    missing: Mapping[str, str] = field(default_factory=dict)
    #: How many connectors the person can use, and those that the tools above belong to.
    connectors: int = 0

    def record(self) -> dict[str, Any]:
        """Ids only: what the person and an operator may read of the look later."""
        tools = [f"{one['server']}/{one['tool']}" for one in self.tools]
        return {
            "use_cases": [one["id"] for one in self.use_cases],
            "agents": [one["id"] for one in self.agents],
            "tools": tools,
            "operations": [one["op"] for one in self.operations],
            "connectors_fitting": sorted({str(one["server"]) for one in self.tools}),
            "connectors_available": self.connectors,
            "missing": dict(self.missing),
        }


def _cost(entry: Mapping[str, Any]) -> int:
    return tokens_of(json.dumps(entry, sort_keys=True, default=answer_default))


def within(
    entries: Iterable[Mapping[str, Any]], *, most: int, tokens: int, schema: str
) -> tuple[list[dict[str, Any]], int]:
    """The first ``most`` entries in ``tokens``, and what is left of them.

    An entry whose schema has no room stays without it, so its name is not lost; ``find``
    with that name returns the schema.
    """
    kept: list[dict[str, Any]] = []
    for entry in list(entries)[:most]:
        whole = dict(entry)
        if _cost(whole) > tokens:
            whole.pop(schema, None)
            whole["schema_left_out"] = True
        if _cost(whole) > tokens:
            break
        tokens -= _cost(whole)
        kept.append(whole)
    return kept, tokens


def _line(entry: Mapping[str, Any]) -> str:
    return json.dumps(
        entry, sort_keys=True, separators=(",", ":"), default=answer_default
    )


def rendered(look: Look, *, typed: bool) -> str:
    """The look as the data that stands with the request; empty when nothing fits.

    With ``typed`` the tools are tools of the run by themselves, so only their names stand
    here and the schemas are not sent twice.
    """
    tools = [
        {"server": one["server"], "tool": one["tool"]} if typed else one
        for one in look.tools
    ]
    parts = [
        (title, entries)
        for title, entries in (
            ("Use cases that fit", look.use_cases),
            ("Agents that speak of it", look.agents),
            ("Connector tools that fit", tools),
            ("Operations that fit", look.operations),
        )
        if entries
    ]
    lines = [f"{title}:\n" + "\n".join(map(_line, found)) for title, found in parts]
    if look.missing:
        why = "; ".join(f"{part} ({look.missing[part]})" for part in look.missing)
        lines.append(f"Not looked up: {why}")
    return "\n\n".join(lines)
