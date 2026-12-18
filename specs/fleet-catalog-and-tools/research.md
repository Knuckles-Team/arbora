# ARBORA-FLEET — Research

## Grounding

- Entry point: `arbora/mcp_server/serving.py:40` (`register_intent_surface`) registers the intent tools that `arbora/api/mcp/verbs.py:527` (`make_verb`) builds.
- Registry: `arbora/api/ops/registry_factory.py:17` (`get_registry`) builds the registry, owned by `ARBORA-FLEET-R011`.
- Dispatch chokepoint: `arbora/api/invoke/pipeline.py:1157` (`invoke`) runs `_admission_gate` (`:543`) before `_confirmation_gate` (`:556`).
- Durable effects: `arbora/api/invoke/pipeline.py:656` (`_reserve_journal_entry`) reserves each write-back effect, owned by `ARBORA-FLEET-R003.10`.
- Fleet operations: `arbora/api/ops/fleet.py:306` (`handle_fleet_operation`) serves the `fleet.*` operations.
- Catalog read: `arbora/api/domain/fleet/catalog_reader.py:51` (`FleetCatalogIntegrityError`) guards the reader of `ARBORA-FLEET-R051.1`.
- Catalog items: `arbora/fleet/catalog_items.py:461` (`compute_schema_fingerprint`) and `:634` (`connector_items`).
- Onboarding: `arbora/fleet/onboarding.py:463` (`FleetOnboarding.onboard`) and `arbora/fleet/onboarding_service.py:548` (`start_fleet_onboarding`).
- Proxied calls: `arbora/fleet/multiplexer.py:631` (`call_proxied_tool`) and `:1147` (`tool_dispatchable`).
- Session loads: `arbora/fleet/session_loads.py:55` (`SessionLoads`), owned by `ARBORA-FLEET-R018`.
- Source report: `arbora/api/ops/federation.py:256` (`connected_sources`) and `arbora/api/ops/_common.py:159` (`require_sources_block`).
- Coverage: `arbora/fleet/coverage.py:147` (`check_fleet_coverage`), owned by `ARBORA-FLEET-R060.2`.
- Catalog kinds: `arbora/gateway/registry_models.py:254` (`KIND_SPECS`), extended by `ARBORA-FLEET-R098`.
- Refusal shape: `arbora/api/ops/engine_calls.py:120` (`unavailable`) answers the plain code `UNAVAILABLE`.
- Store: the engine holds every durable record, for example the pins of `arbora/fleet/pin_store.py:34`.
- Cross-repo row: `MEDULLA-TYPED-PACKS-R821` provides the skill row `domain` and `tags` for `ARBORA-FLEET-R098`.

## Assumptions

- A-1: The engine owns facts, decisions and catalog storage. Status: resolved-by-fact `arbora/api/ops/engine_calls.py:120`. Decision: Arbora forwards engine answers and holds no store.
- A-2: Clauses state the current code when code and row text differ. Status: decided D-5. Decision: the row text keeps the target, and research records each gap.
- A-3: A refusal code without an underscore cannot appear in a `Refuses:` clause. Status: decided D-3. Decision: such rows say `Refuses: none.` and name the code in the outcome.
- A-4: The skill catalog page depends on engine skill rows. Status: decided D-1. Decision: `ARBORA-FLEET-R098` depends on `MEDULLA-TYPED-PACKS-R821`.

## Gap sweep

- crud: ARBORA-FLEET-R003.2
- consumers: ARBORA-FLEET-R052.1
- config: ARBORA-FLEET-R059.1
- docs: ARBORA-FLEET-R092.5
- observability: ARBORA-FLEET-R024.750
- security-privacy: ARBORA-FLEET-R019.1
- performance: ARBORA-FLEET-R026.1
- deploy: ARBORA-FLEET-R085.1
- non-goals: n/a: this spec stores no facts and runs no reasoning. The engine owns both.

## Contradictions

- same-repo: C-3, C-4, C-5, C-6, C-7
- cross-repo-index: C-1, C-2
- constitution: none found. Every row serves its operation through the registry, as article R-I requires.
- ecosystem-boundaries: none found. Medulla owns skill storage and the report methods. Arbora serves them.
- C-1: An earlier draft of `ARBORA-FLEET-R098` replaced `MEDULLA-TYPED-PACKS-R821` after reading a stale index. The row exists on medulla main and adds `domain` and `tags` to the skill row. Resolution: decided D-1.
- C-2: Medulla `MEDULLA-CQ-RESEARCH-R010` and its contract name `ARBORA-FLEET-R052.6` as provider. The row exists here and in the index, but `report.research_evidence` is not built. Resolution: resolved ARBORA-FLEET-R052.6
- C-3: `ARBORA-FLEET-R052.1` and `ARBORA-FLEET-R052.6` name `ENGINE_METHOD_UNAVAILABLE`. The served code answers `UNAVAILABLE` at `arbora/api/ops/engine_calls.py:120`. Resolution: decided D-2.
- C-4: Many rows refuse with plain `UNAVAILABLE`, lowercase codes or untyped errors. Examples are `ARBORA-FLEET-R012.2`, `ARBORA-FLEET-R015.5`, `ARBORA-FLEET-R024.13` and `ARBORA-FLEET-R035`. Resolution: decided D-3.
- C-5: Several rows call built code planned or new. Examples are `ARBORA-FLEET-R006.2`, `ARBORA-FLEET-R022`, `ARBORA-FLEET-R033.1` and `ARBORA-FLEET-R034.1`. Resolution: decided D-4.
- C-6: Stale paths, line numbers and symbol names in many rows disagreed with the code. Resolution: resolved in each row's text, which now names the current file, line and symbol.
- C-7: In some rows the code lags the stated behaviour. Resolution: decided D-5. The rows and their gaps follow.
- Lagging rows, part 1: `ARBORA-FLEET-R009.2` never calls `acquire_capacity` from `route`. `ARBORA-FLEET-R005.1` has no projection call in the A2A service.
- Lagging rows, part 2: `ARBORA-FLEET-R041.3` passes no trigger from `onboard_fleet`. `ARBORA-FLEET-R041.5` returns only the snapshot from `health_payload`.
- Lagging rows, part 3: `ARBORA-FLEET-R036.5` returns the engine pack status, not the contract. `ARBORA-FLEET-R037.2` returns agent names and starts no agent.
- Lagging rows, part 4: `ARBORA-FLEET-R041.20` renewal has no authority in the composed hosts. `ARBORA-FLEET-R003.8` makes no receipt readback call.
- Lagging rows, part 5: `ARBORA-FLEET-R092.1` checks examples at call time, not at registry build. `ARBORA-FLEET-R092.4` puts no fresh `resubmit` into `PLAN_MISMATCH`.
- Lagging rows, part 6: `ARBORA-FLEET-R092.6` has no caller of `require_candidate`. `ARBORA-FLEET-R093.3` resets no seed state between tasks.
- Lagging rows, part 7: `ARBORA-FLEET-R085.1` reports error types only. `ARBORA-FLEET-R085.2` skips the role check when no manifest is passed.
- Lagging rows, part 8: `ARBORA-FLEET-R043.4` refuses a held source instead of leaving it out. `ARBORA-FLEET-R043.1` serves one source per plan.
- Lagging rows, part 9: `ARBORA-FLEET-R041.13` checks only the `Document` mapping. `ARBORA-FLEET-R041.4` maps no `ONTOLOGY_ORPHAN` code.
- Lagging rows, part 10: `ARBORA-FLEET-R042.2` always passes `admitted=True`. `ARBORA-FLEET-R042.4` records no `contracts_skipped` reason.
- Lagging rows, part 12: `ARBORA-FLEET-R042.4` holds a contract without a credential reference with a plain reason. Arbora emits no `CONTRACT_SECRET` code.
- Lagging rows, part 11: `ARBORA-FLEET-R059.3` stores pins as engine control leases. `ARBORA-FLEET-R027.6` calls the service directly, not over a served surface.
- C-8: `EMPTY_ANSWER` and `ENGINE_METHOD_UNAVAILABLE` appear in row text, not in served code. `EMPTY_ANSWER` is only a test assertion message. Resolution: decided D-6.

## Decisions

- D-1: `ARBORA-FLEET-R098` depends on `MEDULLA-TYPED-PACKS-R821`. That row specifies `domain` and `tags` on `FleetSkillRow`. Rows R100.3 and R700.7 do not specify `domain` or `tags`, so they are not the provider.
- D-2: The rows keep `ENGINE_METHOD_UNAVAILABLE` as the specified code. The served code answers `UNAVAILABLE` until the owning change adds the specified code.
- D-3: A row whose refusal has no upper-snake code with an underscore says `Refuses: none.`. Its outcome names the code it answers.
- D-4: Status is computed, so no planned marker is removed by hand. The clauses describe the built code.
- D-6: `EMPTY_ANSWER` and `ENGINE_METHOD_UNAVAILABLE` stay in `Refuses:`, because their rows name them for planned behaviour. `EMPTY_ANSWER` labels a failed probe test, and `ENGINE_METHOD_UNAVAILABLE` waits for the engine method (D-2).
- D-5: Each row keeps its target behaviour. The clauses state what the code does today. Each gap in C-7 is delivery work for that row.

## Alternatives

- Rewrite each lagging row to match the code. Rejected: it would erase the specified target behaviour that the owner set.
- Depend on `MEDULLA-TYPED-PACKS-R100.3` and `MEDULLA-TYPED-PACKS-R700.7`. Rejected: neither row carries `domain` or `tags`.
- Invent upper-snake codes for the untyped refusals. Rejected: a refusal code must exist in the code or in the row text.

## Review

- Author: spec-readiness author agent FCT
- Reviewer: spec-readiness reviewer agent FCT-REV
- R-1: `ARBORA-FLEET-R098` and its contract used `MEDULLA-TYPED-PACKS-R100.3` and `R700.7` after a stale index read. `MEDULLA-TYPED-PACKS-R821` exists on medulla main and specifies `domain` and `tags` on `FleetSkillRow`. Closed by: ARBORA-FLEET-R098 (restored R821 as Depends and as contract Provider) and decided D-1.
- R-2: Sample size is 111 of 280 counted leaf rows. I took every fourth leaf row (70) and 48 refusal rows. Rows: R001, R002.4, R002.8, R003.2, R003.5, R003.9, R005.3, R006.2, R006.3.4, R007.2, R008.1, R009.1, R009.2, R009.3, R012.2, R014.3, R015.1, R015.2, R015.3, R015.4, R015.6, R016, R018, R019.1, R021.1, R022, R024.11, R024.15, R024.16, R024.17, R024.19, R024.2, R024.7, R027.4, R027.7.1, R029.1, R030, R033.2, R034.12, R034.14, R034.15, R034.4, R034.8, R036.4, R037.2, R037.3, R037.4, R037.6, R039.2, R039.3, R040.1, R041.10, R041.13, R041.14, R041.19, R041.2, R041.6, R042.2, R042.4, R042.6, R043.4, R043.7, R044.1, R044.5, R051.2.1, R052.1, R052.4.1, R052.4.5, R052.6, R054, R057, R059.3, R059.5, R059.7, R060.2, R060.4, R060.6, R061, R062, R063, R064.1, R068.1, R072, R073.1, R075, R076.1, R077, R078, R080.1, R081.1, R082.1, R083.2, R084, R085.2, R086, R087, R088, R089, R090, R092.1, R092.3, R092.4, R092.6, R093.1, R093.2, R093.3, R094.1, R094.2, R094.3, R094.5, R095. I opened each cited file and symbol, and I read the Trigger, Outcome and Refuses against the code. Closed by: ARBORA-FLEET-R001
- R-3: I machine-checked all 117 leaf rows with a Refuses code. Each code exists in code or in row text. About 60 were read for reachability from the row trigger. Closed by: ARBORA-FLEET-R015.3
- R-4: `ARBORA-FLEET-R015.3` listed `PROVISIONING_RATE_LIMITED`, which the unreadable-ledger path never emits. The path answers the lowercase denial `ledger_unreadable`, already in the Outcome. Refuses is now none. Closed by: ARBORA-FLEET-R015.3
- R-5: Eight rows hid a single-word `UNAVAILABLE` refusal outside the Outcome, against D-3. The Outcome now names the code. Closed by: ARBORA-FLEET-R024.15, ARBORA-FLEET-R060.4, ARBORA-FLEET-R060.6, ARBORA-FLEET-R062, ARBORA-FLEET-R073.1, ARBORA-FLEET-R078, ARBORA-FLEET-R084, ARBORA-FLEET-R088
- R-6: Cited lines were stale: `multiplexer.py` has 1373 lines, but rows cited lines 2508, 2562, 2576 and 7158. Other stale cites were the `invoke` line 1021, `routes.py:122`, `app.py:208`, `multiplexer_ops.py:234` and `:215`, `repository.py:283`, `fleet_composition.py:135` and `models.py:348`. Closed by: ARBORA-FLEET-R081.1, ARBORA-FLEET-R060.2, ARBORA-FLEET-R084, ARBORA-FLEET-R088, ARBORA-FLEET-R059.3
- R-7: `ARBORA-FLEET-R092.4` listed `PLAN_MISMATCH`, but its trigger was only the preview. `PLAN_MISMATCH` arises on a stale resubmit. The trigger now names it. The test `PT-203` names a test that is absent, so it now carries the planned marker. Closed by: ARBORA-FLEET-R092.4
- R-8: `ENGINE_METHOD_UNAVAILABLE` has no code anywhere in arbora, and `EMPTY_ANSWER` exists only as a test assertion message. Both stay because their rows name them for planned behaviour. Closed by: decided D-6
- R-9: `ARBORA-FLEET-R042.4` names `CONTRACT_SECRET`, but arbora holds the contract with a plain reason and never emits the code. Closed by: decided D-5
- R-10: D-3 check: each single-word code row names its code in the Outcome (`ARBORA-FLEET-R012.2`, `ARBORA-FLEET-R060.3` and the rows of R-5). Closed by: decided D-3

## When a capability earns a dedicated tool (ARBORA-FLEET-R092.6)

- Unknown: whether the generic `op` plus `params` path is hard enough for a small model that some families need their own tool.
- Finding: the generic path has three places where a small model guesses: the op id, the nesting of `params`, and the preview then resubmit step. Rows `ARBORA-FLEET-R092.1` to `.5` remove each guess with a copyable example, a fix-naming refusal, ranked candidates and a stated resubmit call. A dedicated tool adds a surface that every client must load into a small context, so it has a standing cost.
- Decision: add a dedicated tool for a family only when its first-try pass rate stays below 0.80 on the reference profile in two consecutive recorded runs after the usability rows are delivered, and the dominant failure kind is not a capability that does not exist. The threshold is the knob `dedicated_tool_threshold`.
- Decision: the first-try gate threshold for a release is 0.90 on the reference profile; the gate row `PIPE-GATES-R107` owns it and its research entry gives the reasoning.

## R093.2 carries no exemption list

The first cut of the coverage check allowed a closed exemption file. A file of exemptions only
grows: each new family is the cheapest to exempt and the suite stops measuring it. Every
family now needs a task, and the refusal names the file and the shape to add, so covering a
new family is one data entry.

## R092.5 names the file that registers the tools

The row named a registration module that does not exist. The six intent tools are built by
`make_verb` and attached by `arbora/mcp_server/registration.py`, so the caller chain now names
that file. The descriptions are data in one module that `make_verb` reads.
