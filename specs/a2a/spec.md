# ARBORA-A2A — A2A projection, streaming, history and tool-subset admission

Part: arbora.a2a — A2A Serving

Depends-on: [MERISTEM-RUN-R017.2](https://github.com/Knuckles-Team/meristem/blob/main/specs/run/requirements.md), [MERISTEM-RUN-R017.5](https://github.com/Knuckles-Team/meristem/blob/main/specs/run/requirements.md)
References: [TUIG-RUNTIME-R012.5.2](https://github.com/Knuckles-Team/tuig/blob/main/specs/terminal-runtime/requirements.md)

## A2A task and approval projection
### Status legend

`READY FOR IMPLEMENTATION` describes this build contract, not working code. `BUILDING` means source is in progress. `SOURCE LANDED` means it is on the default branch. `ACCEPTED` requires exact default-branch contract, security, and served-path evidence from [test-spec.md](test-spec.md). Do not infer acceptance from a focused test or an A2A card alone.

### User stories and scope

An authenticated A2A caller can discover permitted agent skills, submit a task, get/list/cancel it, and resume a stream without creating a second task store. When an agent needs a human to approve a tool effect, the original human can review an `input-required` task and respond with a signed, single-use confirmation. A caller can invoke a Arbora operation through A2A with the same scope, policy, effect and error semantics as MCP and HTTP.

Arbora owns the transport, authenticated projection, operation adapter and served composition. The durable WorkItem/task state, human grant and atomic fences belong to the public engine and agent orchestration contracts. Arbora must not persist a second task history, mint a human identity from a service token, or accept an unverified approval claim.

### Requirements

- **A2A-01 Native task methods.** Serve authenticated `/.well-known/agent-card.json` and JSON-RPC `/a2a` methods `message/send`, `message/stream`, `tasks/get`, `tasks/list`, `tasks/cancel`, and `tasks/resubscribe`. `message/send` requires an idempotency key; task IDs are opaque and tenant-bound. Completed admission retries use the authorized durable task read, retaining the reply across process restarts without redispatch. Get/list/cancel enforce the caller's durable authority. Stream/resubscribe use a bounded cursor and return ordered durable events, including terminal state, without lossy in-process task state.
- **A2A-02 Assembly and routing.** Incoming task dispatch uses the existing agent orchestration public port and an engine-backed WorkItem. Agent/capability selection uses caller-filtered assembly with budgeted tool subsets. The A2A task ID maps to the same durable parent/child WorkItem identities used by the dispatcher. Routing ambiguity or missing public contract fails closed. The Agent Card advertises only currently usable, caller-authorized skills and methods.
- **A2A-03 Operation projection.** `arbora.op/invoke {op, params, plan_ref?, idempotency_key?}` passes the verified A2A caller to the hosted operation registry's `invoke` path with `Surface.A2A`. The exact operation scope, Eunomia, subject, effect, reservation, audit and error envelope are reused. Bespoke A2A elevation or direct child-tool execution is retired after equivalent ops are available.
- **A2A-04 Approval request.** A pending effect that needs `Confirm.PLAN` moves its durable task to `input-required` and emits `{task_id, pending_call_id, plan_ref, preview, expiry}` with no bearer material or raw secret params. The pending call and parent/child WorkItem relation are server-attested and durable across pause, restart and replica change. Console-class effects return `STEP_UP_REQUIRED` and a console URL; A2A cannot confirm them.
- **A2A-05 Approval response.** `arbora.plan/confirm` is a signed message from an authenticated human session. It must prove the original eligible human's identity and tenant, the pending call, parent/child task relation, operation and parameter digest, policy and registry revisions, unexpired plan, and a revocable human grant. An agent or service token alone cannot stand in for the human. One atomic compare-and-set consumes the grant/plan immediately before the effect; replay, changed params, different human, expired/revoked grant, canceled task, and stale policy fail without effect. Pending approval remains disabled until this full chain is proven end to end.
- **A2A-06 Failure and receipts.** Unknown methods return JSON-RPC method-not-found. Malformed input returns a privacy-safe validation error. Missing auth or scope, idempotency conflict, unavailable assembly, stale plan, and uncertain effect return stable distinct codes. Native admission idempotency conflicts retain this typed refusal at the A2A boundary, without exposing admission inputs. Cancellation never claims to undo an already committed external effect. Every governed effect has durable audit reservation and linked outcome. A post-effect audit failure is indeterminate and reconciled.
- **A2A-07 Fresh checkout.** Contract and integration tests run with published packages, local fixture identities and ephemeral local services. No private network, sibling checkout or live production identity provider is required to review an external PR.

### Trace coverage

| IDs | Arbora obligation | Delivery |
|---|---|---|
| ARBORA-A2A-R001, ARBORA-A2A-R008 | First-party native A2A facade over public engine and agent ports | NOT ACCEPTED |
| ARBORA-A2A-R002 | Authenticated inbound routing and caller-filtered assembly/tool subset | NOT ACCEPTED |
| ARBORA-A2A-R005 | Durable human tool-call approval exchange and fail-closed activation | NOT ACCEPTED |
| ARBORA-A2A-R006 | `arbora.op/invoke`, `arbora.plan/confirm`, shared operation registry and error projection | NOT ACCEPTED |
| ARBORA-A2A-R003, ARBORA-A2A-R004 | No fleet skill/prompt harvest duplicate; FastMCP 4 served bridge and one owner loop | NOT ACCEPTED |
| ARBORA-A2A-R007 | Pre-effect audit reservation and outcome linkage for approved effects | NOT ACCEPTED |

### Acceptance

1. A fresh public checkout boots A2A using published engine, agent and connector contracts and can run a unary task, durable stream/resubscribe and cancel/get/list against an ephemeral local stack.
2. A representative operation has identical authorization and error result through A2A, MCP and HTTP. A loaded child tool and A2A operation share one policy/audit path.
3. Human approval succeeds once across a pause/restart/replica boundary, and every negative case in [test-spec.md](test-spec.md) proves zero effect. The feature stays unavailable until that proof exists.
4. Quality gates pass at the exact default-branch revision with no duplicate task store, authority shim, private dependency, or scanner suppression.

Requirement IDs are defined in [requirements.md](requirements.md); delivery state per ID is in `status.json`.

## A2A streaming, push notifications and transition-history projection
### Status legend

Status terms (`READY FOR IMPLEMENTATION`/`BUILDING`/`SOURCE LANDED`/`ACCEPTED`) and acceptance evidence rules are defined once by [ARBORA-A2A](#status-legend); this spec's `ACCEPTED` additionally requires the streaming/push/history served-path evidence in [test-spec.md](test-spec.md).

### User stories and scope

An A2A caller needs to know, truthfully, whether this Arbora deployment can stream task updates, deliver push notifications on task state changes, and answer "what happened to this task and when" — before it relies on any of those. Arbora is the process and public door: it may advertise a capability on the Agent Card only when it can actually serve it. AU is the expected harness-facing task-event producer owner. Its durable task/tenant reader contract and public export remain unassigned. EG owns durable transition history. Arbora must project these owner authorities after their required contracts exist. It must not become a second authority.

Depends on [`ARBORA-A2A`](spec.md) (the context-budget subset of the A2A task projection) landing first: this spec's streaming and push projections reuse the same bounded event-cursor and context-budget machinery ARBORA-A2A introduces, rather than inventing a second one.

Arbora owns the transport, authenticated Agent Card projection and typed refusal. [meristem](https://github.com/Knuckles-Team/meristem) owns the harness-facing task-event producer. Its exact durable task/tenant reader requirement and public export remain unassigned. The required events cover launch, step, tool, usage, artifact, receipt and terminal outcomes. [medulla](https://github.com/Knuckles-Team/medulla) (`MEDULLA-DURABLE-KERNEL`) owns the durable, append-only transition-history ledger this spec projects as `tasks/get` history. Arbora must not persist a second WorkItem event log, a second transition-history ledger, or synthesize history from in-process state when the durable authority is unavailable.

### Requirements

- **A2A-H01 Advertise only what is wired.** The Agent Card's `capabilities.streaming`, `capabilities.pushNotifications`, and `capabilities.stateTransitionHistory` fields are each `true` only when a real durable authority object for that capability is wired into the running composition (`A2AStreamingAuthority`, `A2APushNotificationAuthority`, `A2ATransitionHistoryAuthority` per `arbora/a2a/models.py`), and `false` otherwise. No configuration flag, environment variable, or partial/mocked authority can force a field `true` on its own.
- **A2A-H02 WorkItem stream projection, not a shadow log.** `message/stream` and push-notification delivery read directly from the required AU public task-event reader (owner requirement and export remain unassigned) for task status, step, and terminal-outcome updates. Arbora stores no independent copy of that event log; a projection gap (missing or stale event) is surfaced as a typed `UNAVAILABLE`, never backfilled from local state.
- **A2A-H03 Transition history is read-through to medulla.** `tasks/get` with history requested reads the task's full state-transition ledger through to medulla's `MEDULLA-DURABLE-KERNEL` durable authority. Arbora performs no local reconstruction of history from recent events. The response is exactly what the durable ledger returns, or the refusal in A2A-H04.
- **A2A-H04 Typed refusal when the durable history authority is absent.** When no `A2ATransitionHistoryAuthority` is wired, or the wired authority is unreachable, Arbora returns a distinct JSON-RPC error `A2ATransitionHistoryUnavailable` (reusing the `-3201x` block introduced by `ARBORA-A2A-R009.1`'s `-32010`) with a privacy-safe message; it never returns an empty history, a partial in-memory reconstruction, or a generic method-not-found.
- **A2A-H05 Push notifications are best-effort over a durable outbox.** Push delivery is retried from medulla's durable outbox (`MEDULLA-DURABLE-KERNEL-R001` head-only retry/dead-letter semantics), never from an in-process queue that is lost on restart. A push target that repeatedly fails is dead-lettered and reported, not silently dropped.
- **A2A-H06 No capability advertised before ARBORA-A2A context-budget lands.** Until `ARBORA-A2A`'s context-budget subset is on the default branch, the three capability fields in A2A-H01 stay fixed `false` regardless of any authority object passed in; the composition layer refuses to wire a real authority ahead of its dependency.
- **A2A-H07 Caller-visible card matches served behavior at every revision.** A contract test asserts that whichever subset of streaming/push/history is actually exercised by the integration fixture at the exact tested revision matches the Agent Card's advertised capability subset — no field is ever `true` while its serving path is absent, and no field is `false` while its serving path is demonstrably live.

### Trace coverage

| IDs | Arbora obligation | Delivery |
|---|---|---|
| ARBORA-A2A-R009.1 (this repo, landed) | Typed capability-advertisement model refusing untruthful advertisement | LANDED (`R001.1` slice, this PR) |
| AU reader ID unassigned | Durable task/tenant event reader | BLOCKED — AU must publish its contract and export |
| MEDULLA-DURABLE-KERNEL-R001, R028 (medulla) | Durable transition-history ledger and outbox retry/dead-letter this spec reads through to | EXTERNAL — see EG's `specs/durable-graph-kernel` |
| ARBORA-A2A (this repo, dependency) | Context-budget subset this spec's streaming/push cursor machinery reuses | NOT LANDED — blocks A2A-H06 |

### Acceptance

1. A fresh public checkout with no authorities wired serves an Agent Card with all three capability fields `false`, and `tasks/get` history requests and `message/stream` both return the typed refusal in A2A-H04, never a fabricated answer.
2. With a fixture `A2ATransitionHistoryAuthority` and `A2AStreamingAuthority` wired, the same checkout advertises exactly those two fields `true`, `push_notifications` stays `false`, and `tasks/get` history and `message/stream` serve real projected data traceable to the AU/EG fixtures.
3. Quality gates pass at the exact default-branch revision with no duplicate event log, no local history reconstruction, and no suppression of the new refusal's negative tests.

Requirement IDs are defined in [requirements.md](requirements.md); delivery state per ID is in `status.json`.

## A2A context-budget tool-subset admission
### Status legend

`READY FOR IMPLEMENTATION` describes this build contract, not working code. `BUILDING` means source is in progress. `SOURCE LANDED` means it is on the default branch. `ACCEPTED` requires exact default-branch contract and test evidence from [test-spec.md](test-spec.md). Do not infer acceptance from a focused unit test alone.

### User stories and scope

An authenticated A2A caller submits a task whose execution needs more than the trivially routed single agent: a selected agent graph whose tools must fit inside the caller's declared context budget. Arbora owns the admission door for that request — the smallest authorized tool subset that covers the selected agent graph within the caller's `contextBudgetTokens` — and must decide to admit or refuse it with a typed, provenanced result. Arbora does not solve capability assignment itself, does not invent a local heuristic or cached substitute for the real assembly answer, and does not let an unenforceable selection reach execution.

Two other owners' public contracts are load-bearing and are linked here by stable ID, never copied:

- **medulla** owns agent/tool assembly and the `AgentAssemble` operation that derives a legal tool subset for a capability-constrained agent graph: [`MEDULLA-DECISION-ENGINE-001`](https://github.com/Knuckles-Team/medulla/blob/main/specs/decision-engine/spec.md), requirement `MEDULLA-DECISION-ENGINE-R036`.
- **meristem** owns the signed dispatch carrier that must cryptographically bind and let a harness enforce the admitted subset: the meristem signed-envelope row (id unassigned).

Arbora owns admission, refusal, and provenance at the door: given a request naming a selected agent graph and a context budget, it returns either an admitted tool subset grounded in a committed EG assembly answer and carried in a signed AU envelope, or a typed, provenanced refusal. Today both upstream seams are incomplete — EG's `AgentAssemble` returns unavailable and AU's `AgentTurnEnvelope` has no allowed-tool-subset field (`MERISTEM-CONTROL-R035`, opened by this spec) — so this door must fail closed rather than approximate, cache, or silently widen the exposed tool surface.

### Requirements

- **ARBORA-A2A-R016 Typed admission request/decision model.** Arbora defines a typed `ToolSubsetAdmissionRequest` (selected agent graph reference, caller context budget) and `ToolSubsetAdmissionDecision` (admitted flag, admitted tool subset, typed refusal reason, provenance) at the A2A door, independent of any specific upstream wiring. Split into `ARBORA-A2A-R016.1`, the model plus a refusal test proving today's exact fail-closed result, with the live EG/AU wiring remaining open under the parent.
- **ARBORA-A2A-R017 Context-budget-bound subset sourced from EG assembly.** The admission door derives the admitted tool subset only from a committed medulla `AgentAssemble` answer (`MEDULLA-DECISION-ENGINE-R036`) covering the selected agent graph within the caller's context budget. While `AgentAssemble` returns unavailable, admission refuses closed with reason `EG_ASSEMBLE_UNAVAILABLE` and never derives a subset by local heuristic, prior cached result, or partial coverage.
- **ARBORA-A2A-R018 Cryptographic enforcement via the signed AU envelope.** An admitted tool subset is carried only inside the signed AU `AgentTurnEnvelope`'s allowed-tool-subset field (`MERISTEM-CONTROL-R035`) so a harness enforces it at execution time rather than treating it as advisory. While that field does not exist in the signed envelope, admission refuses closed with reason `ENVELOPE_LACKS_ALLOWED_TOOL_SUBSET` even if an EG assembly answer exists, and never dispatches an unenforceable subset.
- **ARBORA-A2A-R019 Fail-closed refusal with typed reason and provenance.** Every admission decision, admitted or refused, carries a stable machine-readable reason (for a refusal) or provenance reference (for an admission) sufficient to audit exactly which upstream answer authorized it. A request is never admitted on the basis of an absent, errored, or timed-out upstream answer.
- **ARBORA-A2A-R020 No advisory, cached, or partial substitute.** The admission door never returns a tool subset that is advisory-only, drawn from a prior request's cached answer, or a partial/best-effort coverage of the selected agent graph. An incomplete upstream answer is a refusal, not a smaller admission.
- **ARBORA-A2A-R021 Fresh checkout.** Contract and unit tests for the admission model and its refusal behavior run with published packages and no private network, sibling checkout, or live production identity provider, so an external PR reviewer can run them unmodified.
- **ARBORA-A2A-R022 Critique-gated output release.** Require typed AU checklist/questions and an EG verdict bound to the exact output. Use held-item admission from `ARBORA-A2A-R006.3` through `.8` and verified-caller prerequisites from `ARBORA-A2A-R006.2.1` and `.5`. Keep the `_send_message` release gate separate from agent routing; routing cannot satisfy critique acceptance.

### Trace coverage

| IDs | Arbora obligation | Delivery |
|---|---|---|
| ARBORA-A2A-R016, ARBORA-A2A-R016.1 | Typed admission request/decision model and its fail-closed refusal test | SPECIFIED |
| ARBORA-A2A-R017 | Context-budget-bound subset sourced only from committed EG `AgentAssemble` | SPECIFIED (blocked on MEDULLA-DECISION-ENGINE-R036) |
| ARBORA-A2A-R018 | Enforcement via the signed AU envelope's allowed-tool-subset field | SPECIFIED (blocked on MERISTEM-CONTROL-R035) |
| ARBORA-A2A-R019 | Typed, provenanced result for every decision | SPECIFIED |
| ARBORA-A2A-R020 | No advisory/cached/partial substitute ever admitted | SPECIFIED |
| ARBORA-A2A-R021 | Fresh-checkout contract proof | SPECIFIED |

### Acceptance

1. A fresh public checkout runs the admission model's unit and refusal tests with no private dependency.
2. Given today's unavailable `AgentAssemble` and tool-subset-less `AgentTurnEnvelope`, every admission request returns the exact typed refusal in [test-spec.md](test-spec.md). No request is ever admitted on an absent upstream answer.
3. Once EG `AgentAssemble` and AU's envelope field land, an admitted decision traces to one committed EG assembly answer and is carried only inside the signed envelope's allowed-tool-subset field; no other path can authorize exposure.
4. Quality gates pass at the exact default-branch revision with no duplicate admission authority, local heuristic fallback, or scanner suppression.

Requirement IDs are defined in [requirements.md](requirements.md); delivery state per ID is in `status.json`.

## Additional owner requirements

- `ARBORA-A2A-R001.2`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-A2A-R001.2.1`: Owner scope and complete acceptance are defined in requirements.md.

## Verified caller and event producer boundaries

R006.2.1 is a Arbora caller-handoff obligation.
AU's current public GraphSession supports caller_from_session and verify_current_from_session without a return-shape extension.
The ambient authenticator discards that resolved session today.
The A2A facade also lacks composed InvokeServices and still refuses operation invocation and plan confirmation.
Production credential provenance, operation-specific scope decisions and shared invocation acceptance remain pending under R006.2.
The synthetic session probe proves compatibility only; it is not deployed acceptance.
R005.2 still requires the full signed human approval chain.
R001 and R010 still require a durable task-event producer and streaming implementation.
Host receipt and log projections remain separately governed by the host spec.

## Scenarios, edge cases and assumptions

### User Story 1 - Submit and follow a task over A2A (Priority: P1)

An authenticated caller discovers the permitted skills on the Agent Card, submits a task with `message/send`, and reads or cancels it with `tasks/get` and `tasks/cancel`.

**Acceptance scenarios**:

1. Given an authenticated caller with the task scope, When the caller sends `message/send`, Then one engine-backed WorkItem exists and the reply names its task id.
2. Given a task in a non-terminal state, When the caller sends `tasks/cancel`, Then the WorkItem moves to the canceled state exactly once.

### User Story 2 - Approve a tool effect once (Priority: P1)

A human approves a pending tool effect through `arbora.plan/confirm`; the effect runs once across a pause, restart or replica change.

**Acceptance scenarios**:

1. Given a task in `input-required` with a pending plan, When the original eligible human sends a signed `arbora.plan/confirm`, Then the effect runs exactly once and the audit record links the approval to the outcome.
2. Given the same confirmation delivered twice or by a different principal, When it is processed, Then no second effect occurs and the refusal is typed.

### User Story 3 - Truthful capability advertisement (Priority: P2)

A caller reads the Agent Card and relies on streaming, push notification and transition-history flags only when a durable authority backs them.

**Acceptance scenarios**:

1. Given no wired authority, When the card is served, Then each of those flags is `false`.
2. Given a wired authority, When the card is served, Then the matching flag is `true` and the matching method works.

### User Story 4 - Time-travel and suspend a run (Priority: P1)

An operator lists the retained checkpoint revisions of a run, forks a new run from one of them with an optional state patch, and approves a suspended run by presenting a value. No effect before the chosen revision runs again, and a suspended run holds no process.

**Acceptance scenarios**:

1. Given a run with 64 retained revisions, When a caller of the same tenant lists them through the MCP door, Then 64 revisions answer with digests and phases, and a caller of another tenant is refused `ACCESS_DENIED`.
2. Given a 12-step run and a revision after step 7, When the caller previews and executes `runs.fork`, Then the preview names steps 8 to 12 as the effects that will run, the new run starts, and the stub tool count of steps 1 to 7 stays 0.
3. Given 1,000 runs suspended at an interrupt, When no approver acts, Then broker polls and lease renewals stay at 0 per second; When an approver presents `runs.resume` on another replica with a valid value, Then the run continues from the interrupt in p95 <= 500 ms.
4. Given a resume value that fails the interrupt schema or a replayed grant, When it is presented, Then it refuses with a typed code and the run stays suspended.

### Edge Cases

- A caller without the required scope, an idempotency conflict, an unavailable assembly, a stale or mismatched plan, and an unknown method each return a typed, privacy-safe error and cause no effect.
- A tool call outside the admitted tool subset is refused before any connector is reached.
- A restart between request and approval, a duplicate delivery and a crash after an effect all keep the effect count at most one.
- A push target that is private or not HTTPS is refused at registration.
- A revision pruned from the 64 retained, a fork patch over 64 KiB, a revision whose phase is `step_inflight`, a second resume of one interrupt and a resume value outside the interrupt schema each return a typed code and change nothing.

### Assumptions

- The durable WorkItem, grant and fence state is owned by the public engine; Arbora holds no second task store.
- The harness-facing task-event reader and the signed dispatch envelope are meristem-owned; rows that depend on them stay SPECIFIED until the owner publishes them.
- Contract and integration tests run from a fresh public checkout with published packages and local fixtures.

## Run revisions, forks and suspension

### Requirements

- **FR-A2A-028**: The host must bind the effect journal port of the harness to the engine effect-receipt methods and serve the retained checkpoint revisions of a run as read operations behind the caller's run-read scope and tenant. Rows: `ARBORA-A2A-R028`.
- **FR-A2A-029**: A run must fork from a retained revision through a previewed, approved write operation that records lineage, repeats no earlier effect and leaves the new run reclaim-safe. Rows: `ARBORA-A2A-R029`.
- **FR-A2A-030**: A run that waits for a person must persist its interrupt, release its lease and hold no process; a verified approver resumes it with a value on any replica, and process runs must survive a crash through the checkpoint store. Rows: `ARBORA-A2A-R030`.

### Success Criteria

- **SC-A2A-028**: Through the MCP door a listing of 64 revisions answers in p95 <= 40 ms, one 64 KiB revision in p95 <= 25 ms, and the effect journal adds p95 <= 3 ms per effect. Rows: `ARBORA-A2A-R028`.
- **SC-A2A-029**: A fork of a 12-step run reaches its first step in p95 <= 400 ms and the count of earlier effects that run again is 0. Rows: `ARBORA-A2A-R029`.
- **SC-A2A-030**: 1,000 suspended runs hold 0 broker polls per second and 0 lease renewals per second, a resume on another replica reaches its first step in p95 <= 500 ms, and 50 seeded kill points of a process run repeat no completed step. Rows: `ARBORA-A2A-R030`.

### Assumptions

- The engine rows `MEDULLA-DURABLE-KERNEL-R028.1.4`, `MEDULLA-DURABLE-KERNEL-R028.1.5` and `MEDULLA-DURABLE-KERNEL-R820.7` and the harness rows `MERISTEM-RUN-R024`, `MERISTEM-RUN-R025` and `MERISTEM-RUN-R027` land first; the rows here stay SPECIFIED until they do. The seams are in `contracts/`.
