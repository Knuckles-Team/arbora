"""A clear intent resolves; an unclear one ranks candidates with examples (ARBORA-FLEET-R092.3)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from arbora.api.mcp.resolve import INTENT_MARGIN, MAX_CANDIDATES, IntentResolver
from arbora.api.mcp.verbs import dispatch_verb
from arbora.api.registry import Verb
from tests.api.test_mcp_verbs import Registry, _op, _op_result, _projection


def _ops(*named: tuple[str, str]) -> Registry:
    ops = []
    for op_id, summary in named:
        op = _op(op_id, Verb.ASK, "read")
        op.summary, op.examples = summary, ()
        ops.append(op)
    return Registry(*ops)


def _run(registry: Registry, intent: str, calls: list[str]) -> dict[str, Any]:
    async def invoke(op: str, *_a: Any, **_k: Any) -> Any:
        calls.append(op)
        return _op_result({"ran": op})

    projection = replace(
        _projection(registry, invoke=invoke), resolver=IntentResolver()
    )
    return asyncio.run(
        dispatch_verb("ask", projection, intent=intent, params={"value": "x"})
    )


@pytest.mark.spec("ARBORA-FLEET-R092.3")
def test_clear_intent_resolves_and_ambiguous_intent_ranks_with_examples() -> None:
    assert INTENT_MARGIN == 0.25 and MAX_CANDIDATES == 5
    registry = _ops(
        ("invoices.list", "List invoices for a customer"),
        ("invoices.export", "Export invoices to a file"),
        ("usage.read", "Read usage for the tenant"),
    )
    calls: list[str] = []
    clear = _run(registry, "read usage tenant", calls)
    assert clear["ok"] and clear["meta"]["resolved_op"] == "usage.read"
    assert calls == ["usage.read"]

    calls.clear()
    unclear = _run(registry, "invoices", calls)
    assert calls == []  # nothing ran
    assert unclear["result"]["resolved"] is False
    ranked = unclear["result"]["candidates"]
    assert 2 <= len(ranked) <= MAX_CANDIDATES
    assert {c["op"] for c in ranked} == {"invoices.list", "invoices.export"}
    for candidate in ranked:
        assert set(candidate) == {"op", "score", "summary", "example"}
        assert candidate["example"]["arguments"]["op"] == candidate["op"]
    assert [c["score"] for c in ranked] == sorted(
        (c["score"] for c in ranked), reverse=True
    )
