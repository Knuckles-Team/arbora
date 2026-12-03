"""Shared builders for the first-try harness tests: tasks, calls and an oracle client."""

from __future__ import annotations

from typing import Any

from arbora.evals.score import Universe
from arbora.evals.tasks import (
    OpCallExpect,
    Suite,
    Task,
    suite_digest,
)
from arbora.evals.transcript import WRITE_TOOLS, Call, Final, Transcript

UNIVERSE = Universe(
    tools=frozenset({"find", "ask", "why", "write", "act", "manage"}),
    ops=frozenset(
        {
            "memory.read",
            "memory.write",
            "fleet.call",
            "workflows.run",
            "decision.list",
            "eg.graph.GetNodesByLabel",
        }
    ),
)


def op_task(
    task_id: str = "t-one",
    *,
    op: str = "memory.read",
    params_match: dict[str, Any] | None = None,
    budget: int = 4,
    family: str = "memory.read",
    area: str = "records",
) -> Task:
    return Task.model_validate(
        {
            "id": task_id,
            "area": area,
            "family": family,
            "prompt": "Read the stored note named plan.",
            "expect": {"type": "op_call", "op": op, "params_match": params_match or {}},
            "budget": budget,
        }
    )


def predicate_task(predicate: str = "answer_cites", **args: Any) -> Task:
    return Task.model_validate(
        {
            "id": "t-predicate",
            "area": "graph",
            "family": "eg.graph",
            "prompt": "How many nodes carry the label Agent?",
            "expect": {
                "type": "result_predicate",
                "predicate": predicate,
                "args": args or {"values": ["agent"]},
            },
            "budget": 4,
        }
    )


def suite_of(*tasks: Task) -> Suite:
    ordered = tuple(sorted(tasks, key=lambda t: t.id))
    return Suite(tasks=ordered, digest=suite_digest(ordered))


def ok(result: Any = None, **meta: Any) -> dict[str, Any]:
    return {"ok": True, "result": result, "meta": meta}


def refused(code: str, **details: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "details": details}}


def call(tool: str, result: dict[str, Any], **arguments: Any) -> Call:
    return Call(tool=tool, arguments=arguments, result=result)


def transcript(task: Task, calls: list[Call], answer: str = "done") -> Transcript:
    return Transcript(
        task_id=task.id,
        profile="reference",
        seed=7,
        suite_digest="d" * 64,
        calls=calls,
        final=Final(answer=answer),
    )


def oracle_transcript(task: Task, verbs: dict[str, str], digest: str) -> Transcript:
    """What a perfect client would do for ``task``: find, preview, resubmit or read."""
    calls = [
        call("find", ok({"items": []}), intent=task.prompt),
    ]
    answer = "done"
    expect = task.expect
    if isinstance(expect, OpCallExpect):
        tool = verbs[expect.op]
        params = dict(expect.params_match)
        if tool in WRITE_TOOLS:
            calls.append(
                call(
                    tool,
                    ok(None, plan={"plan_ref": "arbora_plan:x"}),
                    op=expect.op,
                    params=params,
                )
            )
            calls.append(
                call(
                    tool,
                    ok({"value": 1}),
                    op=expect.op,
                    params=params,
                    plan_ref="arbora_plan:x",
                    execute=True,
                )
            )
        else:
            calls.append(call(tool, ok({"value": 1}), op=expect.op, params=params))
    else:
        args = expect.args
        if expect.predicate == "node_count_gte":
            answer = f"There are {int(args['value'])} matching nodes."
        elif expect.predicate == "answer_cites":
            answer = "It mentions " + ", ".join(map(str, args["values"]))
        calls.append(
            call(
                "ask",
                ok({"rows": [{"key": args.get("key", "k")}]}),
                op="eg.graph.GetNodesByLabel",
                params={},
            )
        )
    return Transcript(
        task_id=task.id,
        profile="reference",
        seed=7,
        suite_digest=digest,
        calls=calls,
        final=Final(answer=answer),
    )
