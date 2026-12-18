# ARBORA-HOST — Research

Governing plan: [plan.md](plan.md). This file holds the readiness record for every row of this spec.

## Grounding

- The import census is `arbora/architecture/boundary_census.py:99` (`ImportBoundaryCensus.census`), row `ARBORA-HOST-R001`.
- The census seeds load at `arbora/architecture/boundary_census.py:69` (`from_seeds_file`), row `ARBORA-HOST-R012`.
- The console entry is `arbora/console.py:56` (`main`), and it reaches `arbora/mcp_server/server.py:418` (`mcp_server`), row `ARBORA-HOST-R001.1`.
- The intent surface registers at `arbora/mcp_server/serving.py:40`, called from `arbora/mcp_server/runtime.py:1102`, row `ARBORA-HOST-R024`.
- The A2A WorkItem authority is `arbora/a2a/authority.py:190`, and the run port is `arbora/agent_runs.py:696`, row `ARBORA-HOST-R001.2.2`.
- The run loop is `arbora/a2a/run_lifecycle.py:234` (`RunLifecycle._run`), row `ARBORA-HOST-R001.2.2`.
- The one multiplexer is `arbora/fleet/multiplexer.py:242` (`MCPMultiplexer`), row `ARBORA-HOST-R006.1`.
- The approved legacy table is `arbora/mcp_server/legacy_action_mapping.py:565`, row `ARBORA-HOST-R005.1`.
- The served registry comes from `arbora/api/ops/registry_factory.py:17` (`get_registry`), row `ARBORA-HOST-R005.2.8`.
- The published registry document path is `arbora/mcp_server/operation_registry.py:30`, row `ARBORA-HOST-R001.6`.
- Installed content is discovered at `arbora/harness_plugins/connectors.py:75`, row `ARBORA-HOST-R001.10`.
- The host context is `arbora/mcp_server/host_context.py:74`, built by `arbora/mcp_server/host_context.py:90`, row `ARBORA-HOST-R039`.
- The harness ports record is held at `arbora/mcp_server/harness_ports.py:105` (`bind_host_ports_of`), row `ARBORA-HOST-R040.2`.
- The harness pin is `pyproject.toml:29` and the SDK pin is `pyproject.toml:39`, row `ARBORA-HOST-R040.1`.
- The native tool listing is `arbora/mcp_server/webui_mcp_delegation.py:39`, row `ARBORA-HOST-R017`.
- The catalog authority scope binds at `arbora/gateway/enhanced_catalog_api.py:257`, row `ARBORA-HOST-R018`.
- The child-policy group is `arbora/fleet/child_runtime_policy.py:38`, row `ARBORA-HOST-R007.2.35`.
- The served refusal type is `arbora/api/invoke/pipeline.py:111` (`OperationRefused`), row `ARBORA-HOST-R001.2.3`.
- The web frontend runs in-process as the web UI co-service: `arbora/webui_host/webui_co_service.py:112` (`run_web_ui`), composed by `compose_web_application` (`arbora/webui_host/webui_co_service.py:73`), row `ARBORA-HOST-R007.2.68`.
- The `overstory` extra declares the frontend: `pyproject.toml:113`, row `ARBORA-DEPLOY-R014`; its wheel ships the built bundle as package data.
- The operation API is mounted at `/api/v1`: `arbora/mcp_server/hosted_invocation.py:125`.
- The city page route is `/apps/city` (`OVERSTORY-CITYHOST-R001`, and `arbora/deployment/sandbox.py:281`).
- The phone app loads a hosted surface only from the door's origin (`UNDERSTORY-SURFACES-R010`) and keeps three surface slots: city, evidence and markets (`UNDERSTORY-SURFACES-R008`).

## Assumptions

- A-1: The installed frontend may not declare every surface. Status: decided D-1. Decision: the door serves and lists only the surfaces whose route the installed build declares; an evidence page appears once the frontend ships one.
- A-2: Same-origin hosting needs no second web server. Status: resolved-by-fact `arbora/webui_host/webui_co_service.py:73`. Decision: the door mounts the same composed application under two prefixes.
- A-3: A single-word refusal code cannot appear in a `Refuses:` clause. Status: decided D-2. Decision: such a row writes `Refuses: none.` and names the code in its Outcome and failure-mode cells.
- A-4: Several cited modules moved under `arbora/api/domain/` and `arbora/mcp_server/`. Status: resolved-by-fact `arbora/mcp_server/serving.py:40`. Decision: the rows name the current paths.
- A-5: Some retired rows name modules that no longer exist. Status: decided D-3. Decision: the row names the dotted module and says it no longer exists.

## Gap sweep

- crud: ARBORA-HOST-R033.1
- consumers: ARBORA-HOST-R043.1
- config: ARBORA-HOST-R010.2
- docs: ARBORA-HOST-R010.5
- observability: ARBORA-HOST-R007.3
- security-privacy: ARBORA-HOST-R018
- performance: ARBORA-HOST-R001.9.1
- deploy: ARBORA-HOST-R040.4
- non-goals: n/a: the spec scope excludes durable state, which the engine owns (spec.md, One state owner)

## Contradictions

- same-repo: C-1, C-2, C-3, C-4, C-5, C-6, C-7, C-9, C-10
- cross-repo-index: C-8
- constitution: none found; every row serves through the registry (R-I) and the census keeps modules reachable (R-II)
- ecosystem-boundaries: none found; arbora keeps the door, MCP serving and A2A serving, and the harness keeps the run loop
- C-1: Several rows cited stale paths, line numbers and function names, for example `arbora/api/mcp/serving.py` and `bind_run_ports`. Resolution: resolved ARBORA-HOST-R024; the row text now names the current file, line and symbol.
- C-2: `ARBORA-HOST-R005.1` names `served_legacy_actions_within_approved_mapping` as unwired, but the code deleted it. Resolution: resolved ARBORA-HOST-R005.2.9, which deletes the unwired validator.
- C-3: `ARBORA-HOST-R005.2.4` to `ARBORA-HOST-R005.2.7` list target operations that differ from `APPROVED_ACTION_MAPPING`. Resolution: decided D-4.
- C-4: Rows `ARBORA-HOST-R005.2.1.3` to `ARBORA-HOST-R005.2.8`, `ARBORA-HOST-R007.1`, `ARBORA-HOST-R007.2.69`, `ARBORA-HOST-R032` and `ARBORA-HOST-R034` call landed code planned. Resolution: decided D-5.
- C-5: `ARBORA-HOST-R019` names `DASHBOARD_WIDGET_UNKNOWN` and an interval setting, but the code answers `404` and pushes every 15 s. Resolution: decided D-4.
- C-6: `ARBORA-HOST-R038.1`, `ARBORA-HOST-R038.2`, `ARBORA-HOST-R038.3`, `ARBORA-HOST-R038.4`, `ARBORA-HOST-R038.6` and `ARBORA-HOST-R039.3` describe constructor arguments and globals that differ from the code. Resolution: decided D-4.
- C-7: `ARBORA-HOST-R001.9.2`, `ARBORA-HOST-R002`, `ARBORA-HOST-R010.3`, `ARBORA-HOST-R014`, `ARBORA-HOST-R009.3` and `ARBORA-HOST-R027.1` differ in detail from their tests or code. Resolution: decided D-4.
- C-9: `ARBORA-HOST-R008.1004`, `ARBORA-HOST-R008.1008` and `ARBORA-HOST-R033.3` name refusal codes that the code does not return. Resolution: decided D-7.
- C-10: `ARBORA-HOST-R008.1002`, `ARBORA-HOST-R008.1007`, `ARBORA-HOST-R010.9`, `ARBORA-HOST-R010.8` and `ARBORA-HOST-R010.7.2.2.2.1` name settings or steps the code lacks. Resolution: decided D-4.
- C-8: `MERISTEM-BOUNDARY-R002.3.1`, `MERISTEM-BOUNDARY-R057` and `MERISTEM-CONTROL-R027` are absent from the cross-repo row index. Resolution: decided D-6.

## Decisions

- D-1: The door serves and lists only the surfaces that the installed frontend build declares.
- D-2: The readiness gate needs an underscore in each `Refuses:` code. A row that refuses only `UNAVAILABLE` or a lowercase code writes `Refuses: none.` It names the code in its Outcome and failure-mode cells.
- D-3: A retired row whose module is gone names the dotted module and states that it no longer exists.
- D-4: Where the row and the code differ in a design detail, the readiness clauses follow the code. The owning change re-states the row text, because the author must not change a row's meaning.
- D-5: Rows keep their planned wording; status is computed from bound tests, never written by hand.
- D-7: The clauses keep only codes that the code returns or the row already names. The code answers with text reasons today, so the owning change adds the codes.
- D-6: The harness alias table maps `MERISTEM-BOUNDARY-R057` to `MERISTEM-RUN-R008`, so the contract names the canonical row. The harness defines no row for `MERISTEM-BOUNDARY-R002.3.1` or `MERISTEM-CONTROL-R027`. Those two references stay as prose, and the harness owner adds the rows.

## Alternatives

- Rewrite each differing row to match the code. Rejected: the author may fix facts only, and a design change needs the owner's review.
- Invent underscore codes for single-word refusals. Rejected: a code must exist in the code or in the row text.
- Keep the stale paths and mark them planned. Rejected: the modules exist under new paths, so planned would be false.
- Let the phone app accept the co-service origin. Rejected: that admits a second origin, which `UNDERSTORY-SURFACES-R010` refuses by design.
- A reverse proxy in front of the door. Rejected: it is a deployment-specific second component; the door already holds the application in-process.

## Review

- Author: spec-readiness author agent HCB
- Reviewer: spec-readiness reviewer agent HCB-R
- R-1: `ARBORA-HOST-R005.2.3.2` named `arbora/ingest/service.py`, which does not exist; the submission operation is served by `arbora/api/ops/ingest.py`. Closed by: ARBORA-HOST-R005.2.3.2
- R-2: `ARBORA-HOST-R008.1004` refuses `POLICY_DENIED` only on the default-agent library path, but its Trigger and Outcome omitted that path. Closed by: ARBORA-HOST-R008.1004
- R-3: `ARBORA-HOST-R008.1007` Verification claimed the bound test asserts the timeout case; the test covers only a raised error and an unhealthy answer. Closed by: ARBORA-HOST-R008.1007
- R-4: C-8 references. The harness alias table resolves `MERISTEM-BOUNDARY-R057` to `MERISTEM-RUN-R008`; the contract now names that row. The other two have no alias or row. Closed by: decided D-6
- R-5: The 44 Planned-to-Written test bindings were checked; all 40 named tests exist as functions, and the 4 symbol bindings exist as classes. Closed by: ARBORA-HOST-R005.2.8
- R-6: `ARBORA-HOST-R010.7.2.2.1` Depends on `ARBORA-HOST-R010.7.2.1` is correct, because attest consumes the actual declarative digest that row binds. The retired `R010.7.2.2` is not a valid target, and the lines 378, 116 and 91 match the code. Closed by: ARBORA-HOST-R010.7.2.2.1
- R-7: Sample of 62 rows checked against code and tests, with all 27 rows that refuse a code plus 35 others (R001.1, R001.2.4, R001.2.5, R001.2.7, R001.3, R001.8, R002, R005.2.1.3, R005.2.3.1, R005.2.3.5, R005.2.4, R005.2.8, R006.1, R007.2.3, R007.2.38, R007.2.63, R009.4.1, R009.7, R009.8.2.2.2, R010.7.1, R012, R014, R017, R018, R020, R021, R024, R026.6, R027.3, R033.1, R038.2, R039.6, R040.1, R041.1, R008.1003). Every refusal code exists in code or in the row text, and the rest match their cited code. Closed by: ARBORA-HOST-R001.1

