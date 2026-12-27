---
name: graph-modeling-and-mutation
skill_type: skill
description: >-
  Design canonical ontology-backed graph models and perform governed mutations
  through Arbora object and memory surfaces. Use for nodes, edges, memories,
  concepts, property or value types, ontology functions, derivations, object
  sets, permissions, indexes, linked materialization, reversible changes, or
  transactional write planning. For low-level native engine compute, storage,
  transaction, or cluster primitives, use graph-engine-and-modalities.
---

# Graph modeling and mutation

Translate a domain change into the existing types, preview it, apply the smallest
governed change and prove the result.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. The tables name operations by
id. Read the parameters of one with `find(op="<operation id>")` before the first
call, and use the tool its `verb` names. An operation this list does not name may
exist: search with `find(intent="...")`.

## Choose the operation

| Need | Operation |
|---|---|
| See the model | `ontology.schema.list`, `ontology.schema.graph`, `ontology.schema.classes`, `ontology.interfaces.list` |
| Check data against its shapes | `ontology.validate` |
| Move a model out | `ontology.portable.export` |
| Import an approved ontology (arbora itself, or the one person of an installation without sign-in) | `deploy.ontology.import` |
| Find and read objects | `ontology.objects.search`, `ontology.objects.get`, `ontology.objects.aggregate`, `ontology.objects.pivot` |
| Edit one object, or take the edit back | `ontology.objects.edit`, `ontology.objects.revert` |
| Run a named action on objects | `ontology.actions.list`, `ontology.actions.apply` |
| Preview a derived property | `ontology.derive` |
| Keep a set of objects | `ontology.object_sets.save`, `ontology.object_sets.list` |
| Low-level nodes and edges | `eg.graph.CreateNodeIfAbsent`, `eg.graph.AddEdge`, `eg.graph.CompareAndSetNodeFields` |
| Remove a node or an edge, or replace every field of a node (needs a plan and an approval) | `eg.graph.RemoveNode`, `eg.graph.RemoveEdge`, `eg.graph.AddNode` |
| Remember something for the caller | `memory.write`, `memory.read`, `memory.list`, `memory.delete` |
| Link two records of the same thing | `entity.approve_link` |
| Raise or settle doubt about knowledge | `knowledge.flag.raise`, `knowledge.flag.resolve`, `curation.proposals.review` |

## Store a text

Store it as a `Document` node with `eg.graph.CreateNodeIfAbsent`. `properties_msgpack` is the
packed properties as a list of byte values:

```python
properties = {
    "type": "Document",
    "title": "Harbour notes",
    "text": text,
    "_shared_scope": "private",
}
params = {
    "node_id": "doc:harbour-notes",
    "properties_msgpack": list(msgpack.packb(properties)),
}
```

`retrieval.search` finds the passage that matches. Always set `_shared_scope`:
`private` keeps the text to its owner, `org` opens it to the tenant. Without it,
everybody in the tenant can read the text.

## Derived facts

Write a derived fact with an edge to every fact it rests on. The engine reads
those edges to mark it stale when a dependency changes:
`eg.query.MaterializationStatus` reads the state, `eg.query.StaleMaterializations`
lists what is stale and `eg.query.RecomputeMaterialization` renews it.

## Workflow

### 1. Model before you change

Search the existing model for an equal type or property and extend it instead of
adding a second vocabulary. Name identity, required properties, direction,
cardinality and tenant. Keep asserted facts, derived facts and memories apart.

### 2. Validate and preview

Run `ontology.validate`, confirm the referenced objects exist, and count what the
change touches with a bounded read. Decide how to take it back before a change
with wide effect. For a design or review request, stop here and return the plan.

### 3. Apply

Call the operation with an `idempotency_key`. Where the answer is a preview, show
it to the person and resubmit it unchanged. Use
`eg.graph.CompareAndSetNodeFields` when others may write the same object.

### 4. Verify

Read the changed objects back, validate again, and check that unrelated objects
did not change. An accepted job is not a finished change.

## Guardrails

- Never go around a policy, an approval or a tenant boundary.
- Never change an unbounded set of objects.
- Never widen a permission as a side effect.
- No credentials or private source data in a model.
