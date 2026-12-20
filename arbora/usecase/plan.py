"""One case compiled into served ``agents.plan_run`` requests (ARBORA-FLEET-R100).

The run is the served operation that already runs an engine-decided task graph
in dependency order with a concurrency bound, each task an agent step that may
call the fleet tools the request names under the caller's own authority:
independent steps run at once, dependent steps wait for what they need, and
arbora adds no scheduler. This module only states the case in that operation's
terms:

- one task per read or reason step, depending on the steps it waits for in the
  same phase;
- an act step is never a task: a tool that needs confirmation is refused inside
  a plan, by design. It is an approval handoff that names the served call
  (``fleet.call`` on its connector tool); the client previews it, the person
  approves the returned plan, and arbora runs it only on that plan reference;
- one phase per approval depth (``arbora.usecase.step_graph``): the first phase
  holds every step that needs no approval, each later phase holds the act steps
  one approval opens and what only waits for them. Each phase is its own
  ``agents.plan_run`` request that the client sends only after the approvals of
  that phase were answered; nothing here approves anything;
- one closing task per phase that states what the phase found, and in the last
  phase the answer in the form the catalogue promises.

Inputs the person must give are listed with where each comes from; the run
asks for them before the first phase.
"""

from __future__ import annotations

from typing import Any

from arbora.usecase.catalogue import CaseStep, UsecaseCase
from arbora.usecase.step_graph import StepGraph, step_graph_for

__all__ = ["compile_run", "render_answer_form"]


def render_answer_form(case: UsecaseCase) -> str:
    """The answer, in the form the catalogue promises: an intro and cited statements."""
    lines = [case.answer_intro or case.question]
    lines += [
        f"- {s.text} (from: {', '.join(s.from_) if s.from_ else 'the run'})"
        for s in case.answer_statements
    ]
    return "\n".join(lines)


def _step_prompt(case: UsecaseCase, step: CaseStep, graph: StepGraph) -> str:
    parts = [f"{step.label or step.id}."]
    if step.agent:
        parts.append(f"Act as the agent {step.agent}.")
    if step.tool:
        parts.append(f"Use the tool {step.connector}/{step.tool}.")
    if graph.after[step.id]:
        parts.append(f"Use what the steps {', '.join(graph.after[step.id])} found.")
    parts.append(f"Question of the case: {case.question}")
    return " ".join(parts)


def _inputs(case: UsecaseCase) -> list[dict[str, Any]]:
    return [
        {
            "step": s.id,
            "label": s.label,
            "from": s.source.from_ if s.source else "person",
            "ref": s.source.ref if s.source else "",
        }
        for s in case.steps
        if s.kind == "input"
    ]


def _call_of(step: CaseStep) -> dict[str, Any]:
    """The served call an approved change makes: a served operation or a connector tool."""
    if step.operation is not None:
        return {"op": str(step.operation["id"]), "agent": step.agent}
    return {
        "op": "fleet.call",
        "server": step.connector,
        "tool": step.tool,
        "agent": step.agent,
    }


def _approval(case: UsecaseCase, step: CaseStep) -> dict[str, Any]:
    approval = next(a for a in case.approvals if a.step == step.id)
    return {
        "step": step.id,
        "label": approval.label,
        "who": approval.who,
        "rules": [dict(r) for r in approval.rules],
        "call": _call_of(step),
    }


def _closing_task(
    case: UsecaseCase, tasks: list[dict[str, Any]], last: bool, number: int
) -> dict[str, Any]:
    depended = {d for t in tasks for d in t["depends_on"]}
    sinks = sorted(t["task_id"] for t in tasks if t["task_id"] not in depended)
    prompt = (
        "Answer in this form, citing the steps it came from:\n"
        + render_answer_form(case)
        if last
        else "State what these steps found, for the next phase."
    )
    return {
        "task_id": "answer" if last else f"phase_{number}_summary",
        "prompt": prompt,
        "depends_on": sinks,
    }


def _phase_tasks(
    case: UsecaseCase, graph: StepGraph, runnable: list[str]
) -> list[dict[str, Any]]:
    steps = {step.id: step for step in case.steps}
    return [
        {
            "task_id": n,
            "prompt": _step_prompt(case, steps[n], graph),
            "depends_on": [d for d in graph.after[n] if d in runnable],
        }
        for n in runnable
    ]


def _phase_tools(case: UsecaseCase, runnable: list[str]) -> list[dict[str, str]]:
    steps = {step.id: step for step in case.steps}
    pairs = sorted(
        {(steps[n].connector, steps[n].tool) for n in runnable if steps[n].tool}
    )
    return [{"server": server, "tool": tool} for server, tool in pairs]


def _phase_width(graph: StepGraph, runnable: list[str]) -> int:
    return max(1, *(len([n for n in stage if n in runnable]) for stage in graph.stages))


def _run_fields(case: UsecaseCase, number: int, run_id: str | None) -> dict[str, Any]:
    """What puts a phase request under its run (ARBORA-FLEET-R100.1)."""
    if run_id is None:
        return {}
    return {"run_id": run_id, "case_id": case.id, "phase": number}


def _phase(
    case: UsecaseCase, graph: StepGraph, number: int, run_id: str | None
) -> dict[str, Any]:
    steps = {step.id: step for step in case.steps}
    members = graph.phases[number]
    runnable = [n for n in members if steps[n].kind != "act"]
    tasks = _phase_tasks(case, graph, runnable)
    closing = _closing_task(case, tasks, number == len(graph.phases) - 1, number)
    tasks.append(closing)
    return {
        "phase": number,
        "steps": list(members),
        "approvals": [_approval(case, steps[n]) for n in members if n not in runnable],
        "request": {
            "plan": {
                "tasks": tasks,
                "output_task_id": closing["task_id"],
                "max_concurrency": _phase_width(graph, runnable),
                "max_steps": len(tasks),
            },
            "fleet_tools": _phase_tools(case, runnable),
            **_run_fields(case, number, run_id),
        },
    }


def compile_run(case: UsecaseCase, run_id: str | None = None) -> dict[str, Any]:
    """The phases of one run, each a ready ``agents.plan_run`` request.

    Returns ``inputs`` (what the person gives and where each comes from),
    ``phases`` (each with the approvals that open it and its request) and the
    ``answer`` form. A case with no approval is one phase. With a ``run_id`` every
    request carries it with the case and the phase number.
    """
    graph = step_graph_for(case)
    return {
        "case": case.id,
        "inputs": _inputs(case),
        "phases": [_phase(case, graph, n, run_id) for n in range(len(graph.phases))],
        "answer": render_answer_form(case),
    }
