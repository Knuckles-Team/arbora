# ARBORA-WORLD — Test specification

Governing spec: [spec.md](spec.md).

| Test ID | Requirement | Proving test | Expected observation |
|---|---|---|---|
| T-001 | `ARBORA-WORLD-R001` | `tests/world/test_world_ops_served.py::test_world_ops_serve_the_envelopes_and_refuse_unbound` | HTTP and MCP `ask` serve the envelopes through the real chokepoint; an uncomposed port fails closed with typed `UNAVAILABLE`. |
| T-002 | `ARBORA-WORLD-R001` | `tests/world/test_world_port_graph.py::test_the_port_reads_the_graph_as_the_bound_caller` | The port reads through `GetNodesByLabel`/`GetNodePropertiesBatch` as the verified caller; no engine method outside the city port's set. |
| T-003 | `ARBORA-WORLD-R002` | `tests/world/test_world_queries.py::test_bbox_keeps_only_points_in_the_box` | The closed box keeps exactly the points inside it; edge points are in. |
| T-004 | `ARBORA-WORLD-R002` | `tests/world/test_world_ops_served.py::test_bbox_refuses_an_inverted_box` | An inverted box, a latitude out of range or a west east of east refuses `INVALID_ARGUMENT` before any read. |
| T-005 | `ARBORA-WORLD-R002` | `tests/world/test_world_port_graph.py::test_bbox_serves_the_box_envelope_and_dedupes` | The box envelope names its labels, dedupes by node id and orders items by id. |
| T-006 | `ARBORA-WORLD-R003` | `tests/world/test_world_queries.py::test_haversine_distance_matches_the_great_circle` | The distance matches the great-circle value within a metre on known pairs. |
| T-007 | `ARBORA-WORLD-R003` | `tests/world/test_world_port_graph.py::test_nearby_orders_by_distance` | Items carry `distance_km` and order by distance then id; a zero radius refuses. |
| T-008 | `ARBORA-WORLD-R004` | `tests/world/test_world_queries.py::test_track_orders_fixes_by_observed_time` | Fixes order by `observedAt` with `fixSequence` breaking ties. |
| T-009 | `ARBORA-WORLD-R004` | `tests/world/test_world_port_graph.py::test_track_serves_the_fix_record` | The fix record joins by mark (id prefix, `registeredMark`, `registration`, `callsign`) and serves `first_seen`/`last_seen`; an asset with no fixes is the empty record. |
| T-010 | `ARBORA-WORLD-R005` | `tests/world/test_world_queries.py::test_timeline_sorts_and_windows` | The timeline sorts by time then id and keeps the closed window. |
| T-011 | `ARBORA-WORLD-R005` | `tests/world/test_world_queries.py::test_time_of_reads_epoch_and_iso` | Epoch seconds and ISO-8601 (with `Z`) read to one aware time; an unreadable time reads as none. |
| T-012 | `ARBORA-WORLD-R005` | `tests/world/test_world_port_graph.py::test_timeline_serves_the_window` | The timeline envelope echoes its window; an untimeable fact is not served as timed. |
| T-013 | `ARBORA-WORLD-R006` | `tests/world/test_world_queries.py::test_rollup_counts_every_class_and_estimates` | The rollup counts every class and its estimate kinds; unreported never counts as observed. |
| T-014 | `ARBORA-WORLD-R006` | `tests/world/test_world_port_graph.py::test_rollup_censuses_the_twenty_classes` | The census reads one bounded read per `geospatial-v1` class and serves `classes_total` and `generated_at`. |
| T-015 | `ARBORA-WORLD-R007` | `tests/world/test_world_ops_served.py::test_entity_resolve_refuses_an_unknown_entity` | An entity neither identity path answers refuses `NOT_FOUND`. |
| T-016 | `ARBORA-WORLD-R007` | `tests/world/test_world_port_graph.py::test_resolve_finds_by_id_then_by_mark` | A direct node-id hit wins; otherwise the mark scan answers; the found node carries its provenance. |
| T-017 | `ARBORA-WORLD-R008` | `tests/world/test_world_queries.py::test_unreported_estimates_never_claim_observed` | A fact whose `estimateKind` does not read is served `unreported`. |
| T-018 | `ARBORA-WORLD-R008` | `tests/world/test_world_ops_served.py::test_every_envelope_echoes_its_query_and_version` | Every envelope carries `version: 1` and echoes its query. |
| T-019 | `ARBORA-WORLD-R007` | `tests/world/test_world_port_graph.py::test_resolve_refuses_a_person_labeled_node` | A `Person`-labeled node the by-id path reaches refuses `NOT_FOUND` and never names the label; a world-model node on the same path is served. |

## Negative and boundary cases

Each proving test above includes the refusal or boundary case its row names: inverted box, out-of-range coordinates, zero radius, a window bound that does not parse, unknown entity, empty answers served as answers. An engine read failure surfaces as the SDK typed error, never as an empty envelope.

## Quality and release proof

`uvx pre-commit run --all-files` and `uv run pytest tests/world` from the repository root; hosted CI is the merge gate. A planned test is added by the code change that lands the row.

## Row test entries

- `ARBORA-WORLD-R009`: `tests/world/test_venue_served.py::test_open_step_and_read_a_land_plan_venue_through_the_door` (planned): a plan opens a venue, a step applies one event, the phase ranking comes from the engine call and an unknown venue refuses NOT_FOUND.
- `ARBORA-WORLD-R010`: `tests/world/test_robot_world_reads.py::test_an_episode_reads_on_a_step_grid_through_the_door` (planned): an episode reads on a step grid with gaps and uncertainty; `tests/world/test_robot_world_reads.py::test_latent_search_returns_tiles_with_direction` (planned): a search returns tiles with episode, step and direction; `tests/world/test_robot_world_reads.py::test_an_envelope_never_holds_frame_bytes` (planned): no envelope holds image bytes.
- `ARBORA-WORLD-R011`: `tests/world/test_robot_world_reads.py::test_error_series_reads_by_horizon_and_direction` (planned): the error series returns by horizon and direction with change points; `tests/world/test_robot_world_reads.py::test_rollouts_mark_predicted_values_predicted` (planned): every predicted value is marked predicted; `tests/world/test_robot_world_reads.py::test_the_reads_cannot_start_an_action` (planned): no read starts or applies an action.

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-WORLD-R009` | ARBORA-WORLD-R001 (an unknown operation or a malformed plan refuses INVALID_ARGUMENT before dispatch) | ARBORA-WORLD-R001 (the world port; an uncomposed port refuses UNAVAILABLE) | n/a: one venue step runs at a time and the port serializes steps per venue | n/a: a refused step changes no venue state | n/a: a step carries its own event identifier and the port ignores a repeat | n/a: the served call carries the deadline of the one door | ARBORA-WORLD-R001 (the one door applies admission, auth and tenant isolation) | ARBORA-WORLD-R008 (the envelope names `version: 1`) |
| `ARBORA-WORLD-R010` | `ARBORA-WORLD-R010` a malformed step grid or a query embedding of the wrong width refuses INVALID_ARGUMENT. | `ARBORA-WORLD-R010` an uncomposed world port refuses UNAVAILABLE. | n/a: the reads are pure and hold no state. | n/a: a read answers whole or refuses. | n/a: a read repeats with the same answer for the same snapshot. | `ARBORA-WORLD-R010` the read clamps to a bounded page and row count. | `ARBORA-WORLD-R010` the reads follow the caller's tenant and policy; no frame bytes cross. | n/a: the reads are new. |
| `ARBORA-WORLD-R011` | `ARBORA-WORLD-R011` a malformed horizon or an unknown episode refuses INVALID_ARGUMENT or NOT_FOUND. | `ARBORA-WORLD-R011` an uncomposed port refuses UNAVAILABLE. | n/a: the reads are pure. | n/a: a read answers whole or refuses. | n/a: a read repeats with the same answer. | `ARBORA-WORLD-R011` the read clamps to a bounded page and row count. | `ARBORA-WORLD-R011` the reads follow the caller's tenant and policy. | n/a: the reads are new. |
