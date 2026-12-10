# Quickstart — ARBORA-WORLD

The shortest path that shows the served world-query family working is the world test group, which provisions its own fixtures; the served proofs drive the real `invoke` chokepoint over HTTP and MCP, so a scenario here is the served behaviour itself.

1. Install the development environment of the repository (`uv sync`).
2. Run the world proofs: `uv run pytest tests/world -q`.

## Serve the box read

1. Run a served process: the host composes the graph world port beside the city port (`arbora/mcp_server/served_finance.py::_with_world_port`).
2. Invoke `world.bbox` with a closed WGS84 box over HTTP, or ask it over MCP (`ask`).
3. Read the envelope: `{version, bbox, labels, items, total, truncated}`, items ordered by id, each carrying its `estimateKind`, its `source` and its `observedAt` when the fact names them.
4. Invoke the same operation with south exceeding north and read the typed refusal: `INVALID_ARGUMENT`, before any engine read.

Test command: `pytest tests/world/test_world_ops_served.py::test_bbox_refuses_an_inverted_box` (the port-level envelope and the pure box filter: `pytest tests/world/test_world_port_graph.py::test_bbox_serves_the_box_envelope_and_dedupes`, `pytest tests/world/test_world_queries.py::test_bbox_keeps_only_points_in_the_box`).

## Refuse what the world model does not hold

1. Ask `world.entity.resolve` for an entity no identity path answers — neither a node id nor a mark.
2. Read the refusal: `NOT_FOUND`, reason `unknown entity` — never an empty node.
3. Point the by-id path at a `Person`-labeled node and read the same refusal: the label is never named.

Test command: `pytest tests/world/test_world_port_graph.py::test_resolve_refuses_a_person_labeled_node` (the unknown-entity refusal at the served surface: `pytest tests/world/test_world_ops_served.py::test_entity_resolve_refuses_an_unknown_entity`).

## Serve an honest timeline

1. Ask `world.timeline` for a closed window; bounds read as epoch seconds or ISO-8601.
2. Read the envelope: `{version, window, items, total, truncated}`, ordered by time then id.
3. Check a fact whose only time-shaped property is `occurredAt` — the mapping contract's place link: it is not on the timeline, because `occurredAt` never reads as a time.
4. Check a fact whose `estimateKind` does not read: it is served `unreported`, never `observed`.

Test command: `pytest tests/world/test_world_port_graph.py::test_timeline_serves_the_window` (the time reading and the honesty flag: `pytest tests/world/test_world_queries.py::test_time_of_reads_epoch_and_iso`, `pytest tests/world/test_world_queries.py::test_unreported_estimates_never_claim_observed`).

## Fail closed when the port is unbound

1. Invoke any `world.*` operation on a served process that did not compose the world port.
2. Read the refusal: `UNAVAILABLE` — a process that did not compose the port serves nothing.

Test command: `pytest tests/world/test_world_ops_served.py::test_world_ops_serve_the_envelopes_and_refuse_unbound`.
