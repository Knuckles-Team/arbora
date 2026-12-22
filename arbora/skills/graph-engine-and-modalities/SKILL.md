---
name: graph-engine-and-modalities
skill_type: skill
description: >-
  Use low-level native medulla engine primitives for storage,
  transactions, SQL, SPARQL/RDF, analytics, reasoning, time series, streams, blobs,
  channels, ledger, finance, mining, tenancy, consensus, resharding, RBAC, and
  administration. Use when work explicitly belongs on the engine data, compute,
  or cluster plane. For canonical ontology design or governed Arbora object,
  memory, node, or edge changes, use graph-modeling-and-mutation.
---

# Graph engine and modalities

Use an engine method directly when no higher operation owns the task, and prove
the result with an independent read.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. The tables name operations by
id. Read the parameters of one with `find(op="<operation id>")` before the first
call, and use the tool its `verb` names. An operation this list does not name may
exist: search with `find(intent="...")`.

Engine methods are operations named `eg.<service>.<Method>`. They carry the
engine's own scopes, so a caller sees only what the engine allows.

## Choose the engine service

| Need | Where to look |
|---|---|
| Nodes, edges, snapshots, forks | `eg.graph.*`, for example `eg.graph.GetNodesByLabel`, `eg.graph.GetNeighborhood`, `eg.graph.Fork` |
| Queries, explanations, causal estimates | `eg.query.*`, for example `eg.query.UnifiedQuery`, `eg.query.CausalEstimate`, `eg.query.CodeNavigation` |
| Graph and numeric analysis | `eg.compute.*`, for example `eg.compute.PageRank`, `eg.compute.BetweennessCentrality` |
| Finance kernels | `market.evaluate`, `eg.finance.*`, `eg.compute.FinanceMarkovTransitionMatrix` |
| Channels between participants | `eg.messaging.*`, for example `eg.messaging.ListChannels` |
| Storage and backup | `ops.backup`, `ops.restore`, `eg.storage.*` |
| Sampled forecasts | `market.forecast.sample` |

`find(intent="...")` with the method or the task in words returns the exact id,
its scopes and its parameters.

## Workflow

### 1. Check that it belongs here

Model changes and object edits belong to `graph-modeling-and-mutation`, questions
to `graph-query-and-explanation`. Stay here for storage, compute, transactions
and administration.

### 2. Bound the work

Name graph, tenant, size and time. Preview a write; prefer a compare-and-set over
a blind overwrite. For a read-only request, stop at the plan.

### 3. Run and verify

Read a mutation back through a normal query. Compare an analysis with a small case
whose answer you know. A repeated call with the same `idempotency_key` must not
write twice.

## Guardrails

- Do not rebuild a graph, vector or numeric loop outside the engine.
- No unbounded whole-graph analysis on an interactive path.
- Never move data across tenants or graphs implicitly.
- Report a method the engine does not have; do not invent a result.
