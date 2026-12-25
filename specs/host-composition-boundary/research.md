# ARBORA-HOST — Research

Governing plan: [plan.md](plan.md). This file holds the readiness record for rows `ARBORA-HOST-R043`, `ARBORA-HOST-R043.1` and `ARBORA-HOST-R044`.

## Grounding

- The web frontend runs in-process as the web UI co-service: `arbora/webui_host/webui_co_service.py:112` (`run_web_ui`), composed by `compose_web_application` (`arbora/webui_host/webui_co_service.py:73`), row `ARBORA-HOST-R007.2.68`.
- The `overstory` extra declares the frontend: `pyproject.toml:113`, row `ARBORA-DEPLOY-R014`; its wheel ships the built bundle as package data.
- The operation API is mounted at `/api/v1`: `arbora/mcp_server/hosted_invocation.py:124`.
- The city page route is `/apps/city` (`OVERSTORY-CITYHOST-R001`, and `arbora/deployment/sandbox.py:281`).
- The phone app loads a hosted surface only from the door's origin (`UNDERSTORY-SURFACES-R010`) and keeps three surface slots: city, evidence and markets (`UNDERSTORY-SURFACES-R008`).
- `decide_run` (`arbora/agent_runs.py:393`) returns `default_run_plan` and ignores `metadata["run_plan"]`; meristem's `resolve_plan` takes the host's plan unchanged (`MERISTEM-RUN-R019`); medulla's `Decide` owns named plans (`MEDULLA-DECISION-ENGINE-R903`).

## Assumptions

- A-1: The installed frontend may not declare every surface. Status: decided D-1. Decision: the door serves and lists only the surfaces whose route the installed build declares; an evidence page appears once the frontend ships one.
- A-2: Same-origin hosting needs no second web server. Status: resolved-by-fact `arbora/webui_host/webui_co_service.py:73`. Decision: the door mounts the same composed application under two prefixes.
- A-3: the engine serves the `RunPlan` question. Status: open until `MEDULLA-DECISION-ENGINE-R903` is implemented; until then a named run refuses RUN_PLAN_UNKNOWN rather than run the default plan.

## Gap sweep

- crud: n/a: the rows serve reads only
- consumers: ARBORA-HOST-R043.1; ARBORA-HOST-R044 (meristem's run loop consumes the plan)
- config: n/a: the rows reuse the web UI switch and the public base URL
- docs: n/a: the contract documents the paths
- observability: n/a: the pages are served by the existing request logging
- security-privacy: ARBORA-HOST-R043
- performance: n/a: static pages
- deploy: ARBORA-HOST-R043
- non-goals: n/a: new pages are the frontend's rows, not arbora's

## Contradictions

- same-repo: none found against `ARBORA-HOST-R007.2.68`, which keeps the co-service on its own port
- cross-repo-index: none found; the frontend owns the pages (`OVERSTORY-CITYHOST-R001`) and the phone app consumes them
- constitution: none found
- ecosystem-boundaries: none found; arbora is the one door and the frontend keeps what a person sees
- cross-repo (R044): none found; meristem holds no plan catalog (`MERISTEM-RUN-R019`) and medulla owns decisions

## Alternatives

- Let the phone app accept the co-service origin. Rejected: that admits a second origin, which `UNDERSTORY-SURFACES-R010` refuses by design.
- A reverse proxy in front of the door. Rejected: it is a deployment-specific second component; the door already holds the application in-process.
- (R044) Keep a named-plan table in arbora. Rejected: which plan a name selects is a decision, and decisions are medulla's.

## Computing capacity (ARBORA-HOST-R052)

Measured on a development host with 56 cores under other load (load 19 to 24), Python 3.14.

Own CPU time of a warm loading of 110 connectors, sampled, on an arbora of the afternoon of 24 December 2026, before later savings: 48 to 50 s in one process.

| Kind of work | CPU s | Can move to a worker |
|---|---|---|
| Answers of connectors: protocol client, JSON, validation | 13 to 14 | only with the conversation itself (R052.4) |
| Catalog: merge, search bodies | 7 to 8 | partly; it needs the common state |
| Onboarding logic | 6.5 | partly |
| Digests and fingerprints | 6 to 6.5 | yes |
| Encoding of engine requests | 3.4 to 4.1 | runs beside Python already |

First estimate, before anything was built: about half of the 45 s that are left without the ontology parsing could move. The section "Decision" below replaces it.

| Work, wall time | Alone | 2 workers | 4 | 8 | CPU of the main process at 8 |
|---|---|---|---|---|---|
| Read 110 packs, the whole packs come back (55 MB) | 1.23 s | 1.49 s | 0.97 s | 0.81 s | 0.71 s |
| Read and digest them, only the digest comes back | 1.01 s | 0.64 s | 0.39 s | 0.26 s | 0.02 s |
| Headers of 296 skills | 0.33 s | 0.22 s | 0.13 s | 0.06 s | 0.04 s |

| Handed over and back | 0 KiB | 128 KiB | 1 MiB | 8 MiB |
|---|---|---|---|---|
| Time | 0.2 ms | 0.8 ms | 5 ms | 43 ms |

| Private memory of a worker | MB |
|---|---|
| Started, small worker module | 5 to 6 |
| After digests | 26 |
| After whole packs | 33 to 58 |
| With the protocol types loaded | 66 |
| With arbora's server module loaded | 145 |

The first start of the pool takes about 1 s, a later one 0.13 s. It does not shorten the start of arbora: that is the loading of modules, which each process does for itself.

**Decision: no pool.** A pool with a queue, a state machine and limits was built and tested, and taken out again. Only one job was left for it: the preparation of a finished pack (check, digests, definitions). The answers of connectors cannot move (R052.4), and the other work became cheap where it is.

| All 110 packs, CPU time of one core | s |
|---|---|
| Prepare them, before the two repairs below | 5.5 |
| Definitions read by the native YAML parser | 3.3 |
| Each entry digest computed once as well | 2.4 to 2.8 |
| Load the results back in the main process (68 MB, pickled) | 1.3 |
| Only short results come back, the main process reads the documents itself | 0.9 |
| Modules that one worker loads first | 1.6 to 2.2 |
| A copy of a process that has loaded them (120 MB) | 0.005 |

The native parser is as safe as the one before, but not identical: 508 of 150,000 random texts gave another result. Most of these hold tabs. A header with very deep nesting is read now, or counts as empty.

These times were taken on a loaded host (load 42 to 48), so the ratios say more than the seconds. A pool saves the main process the work less the way back: 1.1 to 1.9 s. That is a calculated upper bound, not a measured loading. It is the same at a limit of 4, 8 or 16 cores, because three workers finish the work in about a second and the rest belongs to the main process. It counts in full only while the loading waits for arbora's core and not for the engine.

A pool would pay again when work of clearly more than 3 s that needs little way back can move: when the packs are several times larger or more, or when the review of R052.4 lets the conversation with connectors move. The processes should then be copies of one that has loaded the modules.

Alternatives rejected: sub-interpreters, because the validation, cryptography, reference and XML packages refuse to load in one; the Python without the global lock, because the engine client and three other packages have no build for it.

The conversation with a connector stays in the main process (R052.4 is closed). The answer has to be checked where the decision is made, and a worker would need the credential or the open connection. Its cost was reduced instead:

| Work for the 12,926 tools of 110 connectors | Before | After |
|---|---|---|
| Size check of each descriptor, one pass | 0.65 s | 0.40 s |
| Whole projection of the tools, one pass | 0.75 s | 0.45 s |
| Headers of 734 skills with the C parser | 0.53 s | 0.04 s |

The old and the new size check gave the same judgment for 300,000 random values and for all of these tools. The protocol client also builds the text of its debug messages when nobody logs them. It has no public switch for that, so this stays.

Not measured yet: large answers and schema checks under load.
