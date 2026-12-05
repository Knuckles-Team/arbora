"""Shared builders for the eval harness tests."""

from __future__ import annotations

from typing import Any

from arbora.evals.score import Call, Transcript
from arbora.evals.tasks import Task

KNOWN_OPS = frozenset(
    {"eg.graph.GetNodesByLabel", "ingest.pipeline.run", "decision.list", "fleet.call"}
)


def task(
    task_id: str = "graph-one",
    *,
    area: str = "graph",
    family: str = "eg.graph",
    op: str = "eg.graph.GetNodesByLabel",
    match: dict[str, Any] | None = None,
    budget: int = 3,
) -> Task:
    return Task.model_validate(
        {
            "id": task_id,
            "area": area,
            "family": family,
            "prompt": "List some nodes from my knowledge graph.",
            "expect": {"kind": "op_call", "op": op, "params_match": match or {}},
            "budget": budget,
        }
    )


def call(
    tool: str,
    op: str,
    params: dict[str, Any] | None = None,
    *,
    code: str = "OK",
    details: dict[str, Any] | None = None,
    **extra: Any,
) -> Call:
    return Call(
        tool=tool,
        arguments={"op": op, "params": params or {}, **extra},
        code=code,
        details=details or {},
    )


def transcript(*calls: Call, final: Any = None) -> Transcript:
    return Transcript(calls=calls, final=final)
