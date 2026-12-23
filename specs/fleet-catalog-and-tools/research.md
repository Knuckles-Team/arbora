# ARBORA-FLEET — Research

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

## R101 external servers: authority follows proof

Findings behind the two server classes.

- A class never relaxes a check. A failed check never moves a server to another class. A connector with stale release evidence stays refused with its exact code and cannot be admitted as external (`SERVER_CLASS_CONFLICT`).
- A server's own tool annotations are claims. They are kept for display only. The approved effect decides, and it defaults to write.
- A write tool needs the person's approval for each call unless the operator listed it. Enforcing this in the effect pipeline alone leaves the direct paths open. Each direct path therefore refuses on its own, and one test fails if the list is ignored.
- Skills, prompts and instructions of an external server are text from an untrusted party. They are never composed into a system prompt or an always-on set. The digest covers the instructions, so a change returns the server to pending.
- A literal secret in the seed file is refused. Dropping it silently hid the cause. The row and the log now name the variable and the reference form, never the value.
- A stdio command of an external server runs with the rights of arbora's process. The closed environment limits what it inherits and nothing more. A sandbox row is planned.
- Medulla 3.3.5 has no `DeregisterServer` and no typed record for class, auth, host or command. The registry therefore uses a generic node with a tombstone.
## Computer-use operations through the one door (ARBORA-FLEET-R140)

The owner-approved computer-use feature serves its operations through this family's door:
the served `fleet.call` path and the intent verbs. Arbora owns the one door; the connector
repository owns the target tools. The rollup extends this family because the family owns the
`fleet.call` classification (`ARBORA-FLEET-R015`) and the intent surface.

The design adds no serving path. Every door reaches `invoke`
(`arbora/api/invoke/pipeline.py:1209`) and the handler `handle_fleet_call`
(`arbora/api/ops/fleet.py:609`). The served annotation decides the effect class: observation
tools serve `readOnlyHint`, action tools serve `destructiveHint`. The classification stays
`annotation_effect` (`arbora/fleet/gateway_ops.py:186`). A caller flag lifts nothing
(`ARBORA-FLEET-R015.6`). Target-changing dispatch passes the approval gate of
`ARBORA-IDENTITY-R660` before target contact. Connector refusals pass through unchanged.

Cross-repo seams: the connector owns the state ids, the consent prompt and the approval marker
(`CONN-SYSTEMS-MANAGER-COMPUTER-USE-R002`, `CONN-SYSTEMS-MANAGER-COMPUTER-USE-R005`). The shared
session contract is `SCION-COMPUTER-USE-R001`. The loop is `MERISTEM-RUN-R022`. The evidence store
is `MEDULLA-COMPUTER-USE-R001`. See contracts/computer-use-door.md.

## Grounding

- The one invoke pipeline is `arbora/api/invoke/pipeline.py:1209`; the confirmation gate is `_confirmation_gate` (`arbora/api/invoke/pipeline.py:582`), row `ARBORA-OPS-R009`.
- The served fleet call handler is `handle_fleet_call` (`arbora/api/ops/fleet.py:609`); the `fleet.call` operation registers at `arbora/api/ops/fleet.py:796`.
- The effect classification is `annotation_effect` (`arbora/fleet/gateway_ops.py:186`), row `ARBORA-FLEET-R015.6`.
- The intent surface registers through `register_intent_surface` (`arbora/mcp_server/serving.py:40`); the verbs build with `make_verb` (`arbora/api/mcp/verbs.py:527`) and the `act` verb dispatches at `arbora/api/mcp/verbs.py:347`.
- The HTTP operation route enters `invoke` at `arbora/api/http/routes.py:206`.
- The approval lease helpers live in `arbora/access/approval_leases.py` (`file_approval` at `:128`, the granted probe `granted_approval` at `:202`), rows `ARBORA-IDENTITY-R019.8` and `ARBORA-IDENTITY-R019.9`.
- The refusal code `APPROVAL_REQUIRED` exists at `arbora/api/errors.py:95`.
- The measurement row `ARBORA-FLEET-R140.7` takes its numbers from the Measurements section below.
- City planet: the existing city operations are `arbora/api/ops/fleet_city.py`, bound by `_with_city_ports` (`arbora/mcp_server/served_finance.py`). Their edit layer is one graph node with one version (`arbora/fleet/city_ports.py`), so it conflicts on every parallel write and holds at most 1024 edits.
- City planet: the engine stream log is in use by `bus.send` (`arbora/api/ops/bus.py`). Versioned key-value records are in use by the approval broker (`arbora/api/domain/processes/approvals.py`) and by `memory.write` (`arbora/api/ops/memory.py`).
- City planet: a write as the process identity is `engine_send_as_process` (`arbora/api/ops/engine_calls.py`). The plan flow is `ARBORA-OPS-R007.2`.
- Provider choice: `arbora/core/capability_binding.py:361` (`_the_one`) refuses several providers of a sensitive capability until the operator chooses (`ARBORA-FLEET-R126`).
- Tool effect: `arbora/fleet/gateway_ops.py:186` (`annotation_effect`) reads the effect; nothing compares the connector of a write with an authority.
- Coverage binding: `arbora/api/registry/eg_binding.py:39` binds the source authority methods.

## Measurements

The baseline measurement of the sibling measurement lane recorded per-phase p50, p95 and max
over 30 samples per group. Percentiles are nearest-rank only: the ecosystem's one percentile
method takes the value at rank `ceil(p/100 * N)` over the sorted samples and never uses
linear interpolation. The surface classes are named by capability: the headless browser
driver, the screen dump capture, the video frame grab and the login shell. The source record
lives outside this repository and carries the revision note of the percentile fix.

| Surface class | Phase | p50 ms | p95 ms | max ms |
|---|---|---|---|---|
| browser driver, accessibility-tree snapshot | observe | 12.5 | 15.0 | 17.0 |
| browser driver, screenshot (1280x720 PNG) | observe | 83.2 | 91.8 | 98.0 |
| browser driver, click on a state-changing control | act | 33.4 | 34.5 | 40.3 |
| browser driver, read state region back | verify | 3.0 | 3.2 | 3.2 |
| model route, observation to next-action call | decide | 6063.1 | 12055.7 | 12200.4 |
| login shell, command spawn floor | act | 176.2 | 179.3 | 179.6 |
| login shell, state file read back | observe | 181.3 | 185.2 | 185.3 |
| login shell, state file write | act | 175.0 | 178.0 | 178.3 |
| login shell, write effect check | verify | 175.3 | 178.8 | 180.6 |
| screen dump capture | observe | 89.1 | 94.3 | 106.0 |
| video frame grab (single frame) | observe | 195.9 | 209.4 | 275.7 |

Observation payload facts from the same measurement: an accessibility-tree observation is
293 tokens p50 on the reference fixture; a screenshot observation costs 882 image tokens at
1280x720.

The proposed numeric targets follow the record's rule: each target is the stated multiple of
the measured baseline (3x headroom on the surface phases, 1x no-regression on the decide
phase), kept where it still covers its recomputed product and otherwise re-derived as the
multiple rounded up to a clean value. One target was re-derived: the act p50 draft of 100 ms
sat below its own 3x product of 100.2 ms and is now 105 ms, still under the 176.2 ms
shell-spawn floor it replaces.

| Phase | Target | Derivation |
|---|---|---|
| observe p50 | 270 ms | 3x slowest observe baseline p50 (89.1 ms), kept |
| observe p95 | 300 ms | 3x slowest observe baseline p95 (94.3 ms), kept |
| observe max | 320 ms | 3x slowest observe baseline max (106.0 ms), kept |
| act p50 | 105 ms | 3x browser act baseline p50 (33.4 ms, product 100.2 ms), re-derived to 105; stays under the 176.2 ms shell-spawn floor |
| act p95 | 105 ms | 3x browser act baseline p95 (34.5 ms), kept |
| act max | 125 ms | 3x browser act baseline max (40.3 ms), kept |
| verify p50 | 10 ms | 3x browser verify baseline p50 (3.0 ms), kept |
| verify p95 | 10 ms | 3x browser verify baseline p95 (3.2 ms), kept |
| verify max | 10 ms | 3x browser verify baseline max (3.2 ms), kept |
| decide p50 | 6200 ms | 1x baseline p50 (6063.1 ms), kept: the model call is the cost |
| decide p95 | 12100 ms | 1x baseline p95 (12055.7 ms), kept: same no-regression ceiling |

The measurement row `ARBORA-FLEET-R140.7` states the served caps; the bound test computes p50
and p95 per phase and fails above the cap. The door forwards the observation payload
unmodified, so the token caps hold on the served path. The decide battery shares the model
route with the other agent lanes on the host, so its tail reflects that load.

## Assumptions

- A-1: The computer-use operations reach this repository only through the served `fleet.call` path. Status: resolved-by-fact `arbora/api/ops/fleet.py:609`. Decision: the rollup states the door behaviour for `fleet.call` and adds no second serving path.
- A-2: The effect class of a computer-use call comes from the served annotation, not from caller arguments. Status: resolved-by-fact `arbora/fleet/gateway_ops.py:186`. Decision: the classification stays `annotation_effect`; `ARBORA-FLEET-R015.6` keeps a caller flag from lifting it.
- A-3: The approval state for a target-changing action is the engine control lease of the identity family. Status: resolved-by-fact `arbora/access/approval_leases.py:128`. Decision: `ARBORA-FLEET-R140.3` cites the identity gate `ARBORA-IDENTITY-R660.2`; no second approval store exists in this family.
- A-4: The measurement numbers are the baseline measurement's per-phase p50, p95 and max over 30 samples per surface class. Status: decided D-1. Decision: the caps in `ARBORA-FLEET-R140.7` are the measured values recorded in the Measurements section; the bound tests enforce them; the source record stays outside the repository.
- A-5: One confirmed grant satisfies the preview rule for writes, because its preview states what it allows. Status: decided D-2. Decision: the grant covers append, snapshot write and trim inside six stated facts, and every other action has its own preview.
- A-6: The engine serves an ordered batch append. Status: resolved-by-fact MEDULLA-DURABLE-KERNEL-R899. Decision: the operations refuse `UNAVAILABLE` until the pinned engine has it.
- A-7: The scope `scene:write` fits the planet writes. Status: resolved-by-fact `arbora/api/ops/presence.py:348`. Decision: the presence heartbeat already uses it for players. `fleet:control` would give a player rights over deployments.
- A-5: Every household write tool names its concept. Status: decided D-5. Decision: the connector content gates require `operatesOn`, and a tool without it is not guarded and is listed by the coverage report.

## Gap sweep

- crud: ARBORA-FLEET-R140.1, ARBORA-FLEET-R140.2 (the door reads the child catalog and forwards the call; the rollup adds no stored shape).
- consumers: ARBORA-FLEET-R140.1, ARBORA-FLEET-R140.5 (the MCP, HTTP and A2A doors and the intent surface are the consumers; the loop is a sibling seam).
- config: n/a: the rollup adds no configuration of its own.
- docs: ARBORA-FLEET-R140.1 (the served tool descriptions carry the entry point to every caller).
- observability: ARBORA-FLEET-R140.4, ARBORA-FLEET-R140.7 (the refusal codes are the served signal; the measurement row carries the phase timings).
- security-privacy: ARBORA-FLEET-R140.3, ARBORA-FLEET-R140.8, ARBORA-FLEET-R140.9 (the gate, the content-free evidence and the stop).
- security-privacy: ARBORA-FLEET-R140.3 (the approval gate blocks target-changing dispatch; the identity family owns the decision).
- performance: ARBORA-FLEET-R140.6, ARBORA-FLEET-R140.7.
- city planet: crud ARBORA-FLEET-R160.1, ARBORA-FLEET-R160.2, ARBORA-FLEET-R160.3 and ARBORA-FLEET-R160.6; consumers ARBORA-FLEET-R160.7; observability ARBORA-FLEET-R160.7; security-privacy ARBORA-FLEET-R160.4 and ARBORA-FLEET-R160.5; performance ARBORA-FLEET-R160.8; no new configuration.
- deploy: n/a: the family deploys as part of the server; the rollup adds no deployment of its own.
- non-goals: n/a: the target tools, the observation state ids and the approval decisions are owned by sibling repositories and are named as seams.

## Contradictions

- same-repo: C-2: the default policy lets every computer-use action run with a notice, and the gate rows ask for an approval of every action. Resolution: ARBORA-IDENTITY-R660.5 decides by target class.
- cross-repo-index: C-1: no row of any repository appended the computer-use evidence to the engine. Resolution: ARBORA-FLEET-R140.8.
- constitution: none found; the door fails closed and the approval decision stays with the identity family.
- ecosystem-boundaries: none found; the target surface stays in the connector repository and the loop stays in the run repository.

## Alternatives

- Serve the computer-use tools through a new operation family. Rejected: the family owns the `fleet.call` classification and the intent surface; a second serving path is a second door.
- Gate the action with the plan flow instead of the approval machine. Rejected: the plan flow confirms a plan preview; the action approval gates the concrete call, and the identity family already files the lease (`ARBORA-IDENTITY-R660.1`).
- Translate connector refusals at the door. Rejected: a translation hides the target's reason; the passthrough row keeps the code unchanged.
- Store the approval grant in this family. Rejected: every approval door decides the same control leases (`ARBORA-IDENTITY-R019.9`); a second store is a second authority.
- City planet: a table or a file store in arbora for the log. Rejected: arbora stores nothing, and the engine already keeps ordered streams.
- City planet: the edit layer of `ARBORA-FLEET-R087` for digs. Rejected: one record with one version conflicts on every write and rewrites itself for each dig.
- City planet: a preview for each dig. Rejected: it stops play, and people confirm without reading.
- City planet: a large brush that the player writes directly. Rejected: it makes a second writer and breaks the order that the session server gave out.
- City planet: a reset that deletes at once. Rejected: it is slow for a large world, and a mistake would be final.
- A prompt rule for each agent. Rejected: a client that uses no such prompt would write to the wrong system.
- A setting with connector names per concept. Rejected: it repeats the ontology and names connectors in the core.
- Let the connector write the evidence. Rejected: the door knows the caller, the approval and the tenant, and one writer covers every provider.
- Fall back to a second provider in a session. Rejected: the person consented to one visible session, not to a second hidden one.

## Decisions

- D-1: The measurement caps are the baseline measurement's per-phase p50 and p95 values, recorded in the Measurements section; the bound tests enforce them.
- D-2 (2026-12-21): "Which agent uses this tool, and which one acts" is a question for the graph (ARBORA-FLEET-R137.2). The connector pack carries the facts, and `find` and the census read them there. A kept copy of the coverage document was rejected, because a second store can differ from the pack.
- D-2: The planet grant covers only edits: append, snapshot write and trim, in one world, by one writer, up to 32 m, 10 edits per second for one actor and 30 days. Delete, reset, policy, recipe, restore and every brush above 32 m have their own preview.
- D-3: The log keeps at most 250000 entries that are not folded. One entry costs about 1 KiB of engine memory, so one world costs at most about 250 MiB.
- D-2: Design of `ARBORA-FLEET-R150`. Owner: `arbora/api/domain/fleet/write_authority.py` (new). Cohesion: the guard, the mirror branch and the refusal details change together. Dependency direction: the guard reads the held catalog and the engine binding. Interface depth: one function with two call sites, the preview and the execution. Special cases: a mirror write only. State: none. Environment: one engine read per guarded write.
- D-3: The engine target replaces the operator choice for concepts with a declared order. Two places for one decision would drift.
- D-4: An unreachable engine closes the guarded writes. An open guard would split a list during an outage.
- D-5: The guard covers tools that name a concept. The coverage report lists the others.
- D-6: Gap sweep of this extension: crud: `ARBORA-FLEET-R150.4`; consumers: `ARBORA-FLEET-R150.1`; config: `ARBORA-FLEET-R150.4`; docs: n/a: the operation descriptions document the two operations; observability: `ARBORA-FLEET-R150.5`; security-privacy: `ARBORA-FLEET-R150.2`; performance: `ARBORA-FLEET-R150.2`; deploy: n/a: no new workload; non-goals: n/a: arbora merges no records of two systems.
- D-2: The engine append is synchronous. A session whose events cannot be recorded does not start and does not go on.
- D-3: A stop needs no approval, because it only gives control back to the person.
- D-4: One provider serves one session. The native connector comes first, because it reads an accessibility tree and not only pixels.

## Review

- Author: the computer-use door lane and spec writer group hosts.
- Reviewer: independent review lane (spec-red-team), review before merge.
- R-1: The rollup shared its ID with the external-server family. Closed by: ARBORA-FLEET-R140
- R-2: No row wrote the evidence that the engine stores. Closed by: ARBORA-FLEET-R140.8
- R-3: No operation listed or stopped a live session. Closed by: ARBORA-FLEET-R140.9
