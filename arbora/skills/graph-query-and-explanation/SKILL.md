---
name: graph-query-and-explanation
skill_type: skill
description: >-
  Answer bounded read-only questions over Arbora with grounded evidence. Use
  for natural-language or multi-step data questions, Cypher or UQL reads, local
  or federated semantic search, code navigation, document trees, tables, metrics,
  geospatial lookups, epistemic answers, or cited explanations. For a
  hypothesis-driven multi-source study, mining, learning, or causal evaluation,
  use graph-research-and-analysis.
---

# Graph query and explanation

Turn a question into the smallest safe read plan, run it, and return an answer
that separates evidence from inference.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. The tables name operations by
id. Read the parameters of one with `find(op="<operation id>")` before the first
call, and use the tool its `verb` names. An operation this list does not name may
exist: search with `find(intent="...")`.

## Choose the operation

| Need | Operation |
|---|---|
| A question in plain words | `query.nl` |
| A given query | `query.uql`, `query.sparql`, `query.sql` |
| Passages for a question within a context budget | `retrieval.search`, `retrieval.context.search` |
| A cited line range of one document | `retrieval.documents.list`, then `retrieval.span.read` |
| Nodes of one label, one object, its neighbours | `graph.nodes.list`, `ontology.objects.get`, `ontology.objects.search_around` |
| Definitions, callers and impact in code | `code.context.read`; stored answers with `code.explanations.get` |
| Knowledge-base articles | `kb.articles.read` |
| What a source table means | `schema.context`; the graph's own classes with `ontology.schema.classes` |
| Places and tracks | `world.nearby`, `world.bbox`, `world.track`, `world.timeline` |
| Trends of agent runs, tenant telemetry | `runs.metrics`, `telemetry.read` |
| Saved shared queries | `query.workspace.list`, `query.workspace.get` |

UQL is the engine's own query language: one text pipeline over one snapshot.
Its grammar and worked examples are in
[`references/uql-reference.md`](references/uql-reference.md).

## Confidence and provenance

| Question | Operation |
|---|---|
| What supports or contradicts this claim | `eg.query.ExplainBelief`, `eg.query.ExplainEvidence` |
| Is it believed, and what would change that | `eg.query.EpistemicStatus` |
| What changed between two points in time | `eg.query.WhatChanged` |
| Source and confidence of rows I already have | `eg.query.ExplainProvenanceByIds` |
| Why an expected row is missing | `eg.query.ExplainPolicy` |
| What a decision rested on, or why not another | `decision.provenance.get`, `decision.why_not` |

An engine built without one of these answers with an error that names it. Report
that; do not answer from memory instead.

## Workflow

### 1. Frame the question

State target, scope, time limit and the output wanted. Treat an ambiguous name as
a search term before you use it as an identifier.

### 2. Retrieve narrowly

Start with the most selective operation and a small limit. Do not turn a read
into a write, an ingest or a workflow run.

```text
find(op="retrieval.search", params={"query": "sample service dependency"})
ask(op="query.nl", params={"text": "which services depend on sample-service"})
```

### 3. Cross-check important claims

Confirm a passage with a structural read where you can. Keep the citations, node
ids, confidence and time that came back. Mark every conclusion no source states
as an inference.

### 4. Report

Give the short answer, its evidence, what is uncertain or missing, and the
operation or query used.

## Guardrails

- Pass values as parameters; never paste untrusted text into a query.
- An empty result proves nothing outside the scope you searched.
- Do not show credentials, tokens or data of another tenant.
- Ask for the scope when two readings would give different answers.
