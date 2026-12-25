"""Questions about the tools of a whole tenant are not a person's to ask (ARBORA-OPS-R866.1).

The engine answers four kinds of question from every tool of the tenant, also from the
ones that the person may not see. Arbora asks these kinds itself, for its own operations,
and checks their answers. At the engine's own operation they are refused.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.recommendation_gate import DECIDE_OPS
from arbora.security.operation_result import OpError

__all__ = ["about_every_tool"]

#: The kind of the question, and the way that answers with the person's own tools.
_OWN_WAY: Mapping[str, str] = MappingProxyType(
    {
        "tool_relevance": "Use find with a query.",
        "capability_designation": "Use find with a query.",
        "load_set": "Use find with job_text.",
        "process_plan": "Use process.plan.",
    }
)


def _kinds(value: Any) -> Iterator[str]:
    """Every kind that a request names, at any depth."""
    if isinstance(value, Mapping):
        yield str(value.get("kind"))
        for inner in value.values():
            yield from _kinds(inner)
    if isinstance(value, list | tuple):
        for inner in value:
            yield from _kinds(inner)


def about_every_tool(op_id: str, params: Any) -> OpError | None:
    """Why the engine's own operation does not take this question."""
    if op_id not in DECIDE_OPS:
        return None
    way = next((_OWN_WAY[kind] for kind in _kinds(params) if kind in _OWN_WAY), None)
    if way is None:
        return None
    step = f"This question covers tools that you may not see. {way}"
    return OpError(
        "POLICY_DENIED", {"reason": "question_about_every_tool", "next_step": step}
    )
