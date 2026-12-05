# ARBORA-OPS — Research

Governing plan: [plan.md](plan.md). This file holds comparison notes for rows that extend the served surface. The rows themselves name no other project.

## Comparison with two public projects (rows R857.3 to R857.5, R923, R924, and ARBORA-RELEASE-R003.4.14 to R003.4.17)

TrustGraph is a graph and agent platform. Web-Algebra is an algebra of Linked Data operations that it exposes as tools over MCP and as an executable JSON program.

| Capability of the project | Spec row | State |
|---|---|---|
| MCP server with graph, SPARQL and embedding tools, bearer-token authentication | `ARBORA-OPS-R006` (one operation per wire-callable engine method), `ARBORA-FLEET-R044`, `ARBORA-IDENTITY-R008` | Covered |
| Every operation of the algebra exposed as an MCP tool | `ARBORA-OPS-R006`, `ARBORA-FLEET-R044` | Covered |
| stdio and streamable HTTP transports for the tool server | `SCION-CENTRALIZED-CAPABILITIES-R014` and the HTTP and MCP surfaces of `ARBORA-OPS` | Covered |
| A2A serving, streaming and task history | `ARBORA-A2A-R001`, `R010`, `R011` | Covered |
| REST gateway, OpenAPI document, WebSocket | `ARBORA-OPS` (served operations and OpenAPI), `ARBORA-IDENTITY-R004.4` (WebSocket close codes) | Covered |
| Users, API keys, workspaces, JWT, a no-auth mode | `ARBORA-IDENTITY-R003`, `R005`, `R008`, `R014`, `R017` | Covered |
| Model listing | `ARBORA-OPS-R878` | Covered |
| Token usage and cost reads | `ARBORA-OPS-R024.3` | Covered |
| Prompt and tool configuration as served operations | `ARBORA-OPS-R912`, `R922.4`, `MEDULLA-ORCH-VOCAB-R800` | Covered |
| Tool groups that limit which tools an agent sees | `ARBORA-FLEET-R059` (pins), `find` intent discovery, tool-subset admission in `ARBORA-A2A` | Covered by design: discovery is a ranked read, not a static group |
| Config push to running services | `ARBORA-FLEET-R059`, policy safe reload in `ARBORA-FLEET` | Covered |
| Graph Store protocol in many RDF serializations | `ARBORA-OPS-R857.3` to `R857.5` | New |
| Portable bundles for knowledge and workspaces | `ARBORA-OPS-R923` | New |
| Guided graph traversal with seeds and hop restrictions | `ARBORA-OPS-R924` | New |
| Compile a workflow into one JSON program that runs atomically | `ARBORA-RELEASE-R003.4.1` to `R003.4.13` (`agents.plan_run`) | Covered |
| Iterate a step over a computed list, with one write per target | `ARBORA-RELEASE-R003.4.14` to `R003.4.17` | New |
| Operations as `{"@op": ..., "args": ...}` forms with nested calls | `ARBORA-RELEASE-R003.4.6` (`$ref` bindings between tool steps) | Covered in a different shape: a validated DAG, not nested forms |
| No transactions: effects already done stay done | `ARBORA-RELEASE-R003.4.15` (earlier calls stay done) | Covered |

Decisions and rejected options.

- Rejected: nested operation forms. A nested expression tree hides the call order from the engine that validates the plan. A flat DAG with `$ref` bindings lets the engine check bindings, bounds and cycles before any call.
- Rejected: concurrent iteration. The project leaves the order of iterations open. Arbora runs items in order so the effect journal and replay stay exact.
- Not adopted: a bounded loop with carried state. The engine cannot prove a bound for it before the run.

## Code-intelligence reads: grounding and decisions

## Grounding

- Registry: `arbora/api/registry/eg_binding.py:248`, built from the engine contract, row `ARBORA-OPS-R987`.
- Verb entry point: `arbora/api/mcp/verbs.py`, row `ARBORA-OPS-R987`.
- Existing code read: `ARBORA-OPS-R986`.
- Engine rows: `MEDULLA-REPO-INGEST-R804.2` and `MEDULLA-FEDERATED-QUERY-R654.8`, bound by `contracts/code-intelligence-reads.md`.

## Assumptions

- A-1: The registry lists each engine method from the contract with no arbora code. Status: decided D-1. Decision: `ARBORA-OPS-R987` is a test only and adds no operation.

## Gap sweep

- crud: n/a: every method is a read
- consumers: ARBORA-OPS-R987
- config: n/a: the row adds no setting
- docs: n/a: the contract and this file document the change
- observability: n/a: the registry already traces each call
- security-privacy: ARBORA-OPS-R987
- performance: n/a: the row adds no hot path
- deploy: n/a: the row adds no service
- non-goals: n/a: viewers and per-question operations are out of scope

## Contradictions

- same-repo: none found against `ARBORA-OPS-R986`
- cross-repo-index: none found with `pipelines-hook spec-id-index`; the engine rows `MEDULLA-REPO-INGEST-R804.2` and `MEDULLA-FEDERATED-QUERY-R654.8` provide the reads
- constitution: none found
- ecosystem-boundaries: none found; arbora serves the reads and adds no policy table

## Alternatives

- A bespoke operation per code question. Rejected: the intent tools already reach every engine method, and per-question operations multiply.

- ARBORA-OPS-R007.3 named `arbora/api/mcp/intent_tools.py`, a module that does not exist. The served intent tools are built in `arbora/api/mcp/verbs.py`, so the caller chain names that file only.
- ARBORA-OPS-R915.2 named the heartbeat handler `handle_city_presence_heartbeat`. The served handler is `handle_city_heartbeat`, which R915.1 already registered, so the caller chain names that function.

## Review

- Author: the authoring agent of the arbora spec lane
- Reviewer: an independent read-only review agent in a separate session
- R-1: the registry and scope claims were checked against the tree. Closed by: ARBORA-OPS-R987

## Observer events: the served operation id (rows R960.1, R960.12, R975, R976)

- Finding: the id `events.list` is already served. The market data projection serves `events.list`, `events.search` and `events.get` as finance reads (`ARBORA-DATA-MARKET-R003.2`, `arbora/api/ops/finance.py`). A second operation with that id makes the registry refuse to load (`duplicate operation id`).
- Decision: the observer read is `observer.events.list`, in `arbora/api/ops/observer_events.py`. Its params, result, scope (`events:read`) and refusals are unchanged. Every row that named `events.list` for the observer log now names `observer.events.list`.
- The market `events.*` reads keep their ids; no consumer of those changes.

## Bookmark text query: the refusal code (row R979)

- Finding: `PARAMS_INVALID` is not an arbora error code. The closed set of `ArboraErrorCode` has `INVALID_ARGUMENT` for every parameter validation failure, and the invoke pipeline already answers a param model that fails validation with it before the handler runs.
- Decision: supplying both or neither of `query_embedding` and `query_text` refuses `INVALID_ARGUMENT`. The row text now says so; the exactly-one rule and every other behavior are unchanged.

## R970 and R978: engine names verified against the engine source

`graph.stats.read` first named an engine method `NodeCountBySource` that did not exist. The engine
has `NodeCount` and `EdgeCount` and neither takes a source filter, so the statistics need a new
engine method; it is specified by MEDULLA-FEDERATED-QUERY-R755 and R970 now depends on it. The
review arm of `evolution.proposals.decide` is the engine method `DecisionLogReview`, not
`DecisionLogOpReview`. The `graph` field of `Method::Sparql` and of the graph write event is
specified by MEDULLA-FEDERATED-QUERY-R740.5 and is not yet in the released engine.

## R964 and R965: the store port is specified here

`ops_admin_store` was cited by these rows but no arbora row defines a tenant-graph store and no
implementation is composed. The engine graph catalog (`ListGraphs`) is the one record of which
graphs exist and how far each is materialized, so the rows now define the arbora-owned port
`TenantGraphStore` and an in-process implementation over that catalog, and the served composition
binds it. The module of a class is the `source_id` of its `GraphSchemaClasses` term, the only owning
module the engine declares. Lifecycle is derived from materialization alone, since the engine has
no separate tenant lifecycle record.

## R973 and R977: the sources are bound by the served composition

Both rows read a service no composition bound. The incident records live in a connector, so the
source reads one named connector tool through `fleet.call` and is configured by two settings; with
none set it refuses. The desired status lives in the connector control plane, whose repository port
has no production adapter yet, so the reader is bound over an optional `connector_repository` and
answers null until one is bound.
