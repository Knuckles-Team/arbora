# Seam: dependency-ordered parallel fan-out of use-case hops

Provider: meristem MERISTEM-RUN-R021
Consumer: arbora ARBORA-FLEET-R100

## Wire shape

A use-case run carries the question's hop graph to the run loop as a task graph: nodes with `after` dependencies. The run loop's fan-out runs each topological stage in parallel and starts a node as soon as the nodes it depends on finish. arbora admits the run with a priority (its declared urgency, then its critical-path length) and holds no scheduler of its own.

## Refusal codes

`TASK_GRAPH_CYCLE` and `TASK_GRAPH_DEPENDENCY_UNKNOWN` — the provider refuses a cyclic graph or an unknown dependency before any node runs; arbora lets the run report them.

## Authoritative types

The provider owns the task-graph scheduler of `meristem/harness/task_graph.py` and the fan-out budget of `meristem/harness/fanout.py`. The consumer admits the run through arbora's run admission and serves the prompt of `ARBORA-FLEET-R099.1`.

## Test vectors

The provider vectors are the planned tests of `MERISTEM-RUN-R021` in meristem's `test-spec.md`. The consumer vector is the planned test of `ARBORA-FLEET-R100` in arbora's `test-spec.md`.
