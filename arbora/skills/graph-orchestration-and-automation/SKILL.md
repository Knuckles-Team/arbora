---
name: graph-orchestration-and-automation
skill_type: skill
description: >-
  Plan, delegate, schedule, and verify Arbora work across agents and workflows.
  Use for multi-step goals, agent dispatch, workflow execution, loops, schedules,
  sandboxes, run forks or replay, messaging, bus coordination, reachability,
  approvals, or parallel work with dependency-aware synthesis.
---

# Graph orchestration and automation

Turn a goal into bounded work, run independent parts together, and check the
combined result.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. The tables name operations by
id. Read the parameters of one with `find(op="<operation id>")` before the first
call, and use the tool its `verb` names. An operation this list does not name may
exist: search with `find(intent="...")`.

## Choose the operation

| Need | Operation |
|---|---|
| Run one agent task | `agents.run` |
| Let several agents work together | `agents.run`; the engine finds the agents. `agents.plan` shows the plan before a start |
| Follow, message, pause or stop it | `agents.tasks.get`, `agents.tasks.list`, `agents.tasks.message`, `agents.tasks.pause`, `agents.tasks.resume`, `agents.tasks.cancel` |
| Bound what a run and its agents may use | `budget` of `agents.run`; a person raises it with `agents.tasks.raise_budget` |
| Read what a run did | `runs.get`, `runs.events`, `runs.execution_graph`, `runs.node`; `runs.steps` for a plan that ended without a result |
| Pick an agent, or publish one | `agents.library.list`, `agents.library.get`, `agents.library.create` |
| Stored workflows | `workflows.list`, `workflows.create`, `workflows.run` |
| Goals | `agents.goals.run`, `agents.goals.iterations` |
| Repeat work on a schedule | `schedules.create`, `evolution.schedules.list`, `schedules.runs`, `schedules.pause`, `schedules.resume`, `schedules.delete` |
| Approvals | `approvals.list`, `approvals.get`, `approvals.decide` |
| Hand work between sessions | `workstream.checkpoint`, `workstream.get`, `messaging.inbox.send`, `messaging.inbox.read` |
| Tell a person something | `messaging.channels.list`, `messaging.send`; a person approves the exact message |
| Call a connector tool | `fleet.call`; discover with `fleet.tools` |
| Drive an attended browser page | `browser.discover`, `browser.issue_lease`, `browser.request_call`, `browser.revoke_lease` |

A person decides an approval. An agent may list and show approvals, never decide
its own.

## Workflow

### 1. Define the goal

State the wanted result, limits, evidence and what must not change. Turn vague
words into checks. A single lookup needs no agent.

### 2. Build the work

One task per result that can be checked alone. Add a dependency only where data or
permission needs the order. Mark steps with outside effects. For a plan or review
request, return this and stop.

### 3. Run

```text
act(op="agents.run", params={"message": {"role": "user", "parts": [{"text": "summarise the open incidents"}]}}, idempotency_key="run-1")
ask(op="agents.tasks.list", params={"limit": 10})
```

Start independent tasks together, and give each the goal and its checks.

### 4. Verify and close

Ask every task for evidence and a clear state. Repeat the important checks
yourself. Report a timeout as a timeout. Remove schedules made only for this run.

## Guardrails

- Delegation never widens permission.
- Give child agents no secrets and no unrelated context.
- Bound parallel tasks, depth, retries and time.
- Ask a person before a step that cannot be undone or that others will see.
