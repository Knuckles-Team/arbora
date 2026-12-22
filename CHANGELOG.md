# Changelog

## [Unreleased]

### Added

- Arbora fetches the token of the identity broker itself and renews it before it ends. Set `IDENTITY_BROKER_CLIENT_ID` and `IDENTITY_BROKER_CLIENT_SECRET_REF`; `IDENTITY_BROKER_TOKEN_URL` is needed only when the broker uses another token endpoint. While the identity provider does not answer, arbora keeps serving and `/health/ready` reports `sign_in` as unavailable.
- One function decides whether an approval counts. It names the person, reads the approver group at the moment of use, compares the whole request, and needs an engine that reserves the decision record for its System identity.
- `arbora-identity add-approver` names the first person who may approve. It runs on the host only; a further approver is added with the approval of the present one.
- Operations that a person confirms on the console get their plan without a setting. `ARBORA_PLAN_SEAL_KEY_HEX` (64 hexadecimal digits) is needed only when several arbora processes share these reviews; without it a review ends when arbora restarts.
- Arbora does not place orders or payments in this version. It prepares them; you carry them out at the exchange or the bank. Before, a connector call could place an order. This holds also for emerald-exchange releases that do not declare their payment tools: 0.18.0, 1.0.1, 2.2.0, 2.3.1 and 2.3.15 as installed, and 0.10.0 as read from its source. Payroll runs, balance and credit changes and checkout pages of erpnext-agent 2.6.1, craft-suite-api 0.9.1 and postiz-agent 2.6.0 ask one person for each call. So does the creation of a bank account in ERPNext. A general ERPNext tool shows that person the document type, the document and the method. A payment tool of another connector that does not declare itself as one asks a person for each call, unless its connector declares it as a plain write.
- `ontology.portable.import` and `deploy.ontology.import` count only from a person on the approval page. Connector packs keep their own way.
- A decision on the approval page takes effect at once, also while the engine has no experience with it yet. `standing_authorizations.json` cannot name `approvals.decide`.
- An approval item shows its request. Secret values are masked, and an item says when a value is masked.
- `approvals.list` and `approvals.get` return named fields for the exact call, who asked, when, why and how many people decide. Only a person who may decide reads the call; who asked reads the state. `approvals.get` also says whether the reader could approve or deny now, and what is missing.
- For arbora's own operations an approver reads the values that matter, for example which person joins which group.
- An approver reads the address and the command of a server to be registered, and the issuer of a sign-in provider.
- One approval covers an operation and the one connector call that this operation makes. The approver reads the server and the tool, and the rules of both must be satisfied.
- `AUTH_APPROVAL_CLIENTS` names the clients through which a person approves, for example the client of the web interface. A person may then approve what an agent or a run asked for under their login. What they asked for on the same page still needs a fresh second factor.
- A refusal of an operation that waits for approval names the approval item, who can approve it, where, and why it waits.
- A destructive connector tool without an approval rule can be approved: one person with the role `operator` decides about this one call, within 24 hours. The item says `gate_source: builtin`. A tool that moves money stays refused.
- `FLEET_ALWAYS_ASK` names servers that administer access, secrets or hosts. A person approves each of their calls (`all`), or each that is not a declared read (`changes`). Name the servers that hold secrets in this setting, and switch off their tools that return a secret. An assistant signed in with your login has your rights, also for these servers. A server set to `all` answers only a direct call: agent runs, plans, programs, tool tasks and sources that arbora reads by itself are refused with `direct_call_required`.
- A connector tool that makes or changes a credential, or gives or takes access, asks one person for each call: 182 tools of the released connectors, for example a new user, an invitation, an access token, a role or a shared file. Before, they ran as an ordinary write. The approver reads who gets which right on what, and never a credential.
- `arbora-identity bypass on` lets arbora approve by itself what one named person asks for, for eight hours or up to thirty days. It is off by default and only root of the host switches it. While it is on, anything an agent of that person reads can lead to a critical action without a stop. It never covers payments and orders, nor a connector tool that does not say what it does. Each execution is recorded first, the person sees it in `approvals.list` and gets a message at each switching on and once a day. `approvals.bypass.get` shows whether it is on. See `docs/identity.md`.
- For a connector that does not declare its secret arguments, an approver reads the values that the tool's schema fixes, for example the method, and that the target is not shown.
- A write over HTTP that waits for a confirmation answers with its plan and with how to send it back: the same request with the header `Arbora-Plan-Ref`. `arbora tools run` shows such a call and asks yes or no; without a terminal it prints the plan, and `--plan` confirms it. A connector tool that declares a read is not asked about.
- The sign-in answer says when an installation has no administrator yet.
- The start names each role that the process identity needs for approvals and lacks, and says when nobody can approve yet.
- `agents.tasks.list` and `agents.tasks.get` name the run of a task in `run_id`, for the `runs.*` reads. It is set before the run starts; `state` says whether the task runs.

### Changed

- After an upgrade, run `arbora-identity add-approver` once. Until then nobody can approve, and each refusal names this step.
- **Action needed: name the client of your approval page in `AUTH_APPROVAL_CLIENTS`.** While the setting is empty, each decision needs a session of arbora's own sign-in with a fresh second factor, also for a request of a service. The same holds for these operations: add, change, admit, switch or remove a server, register an outside agent, admit an application, switch tools and skills, activate or bind a policy, set the mode of a project, share a federation source, delegate a finance grant, sync secrets, approve an elevation, review a policy, accept or reject a proposal of the evolution, of the development or of the curation, apply a drift repair, create a connection of a source, endorse an asset. The engine methods that do the same (`eg.*`) are treated the same. None of them works over MCP or inside another operation. **Known limit:** an agent that works under a person's login and holds the scope can still promote a skill tier (`skills.tier.promote`) and ship a harness edit; give the scopes `skills:review` and `harness:edit` only to people whose agents may do that. Name only a client that signs in people through a browser. An automated setup registers its servers in `mcp_config.json` before the start.
- Without sign-in, these operations count only on arbora's own page on the same computer. MCP calls, programs with the local secret and agent runs get `POLICY_DENIED` with the reason `local_page_required`. **Known limit:** a program under your own account can open that page as you can.
- Arbora refuses a decision record that states who approved it. Approve with `decide.recommendation.approve`; it names the person who calls it. An engine method that carries other engine methods (`eg.cluster.BranchWrite`, `eg.transactions.ApplyChangeEnvelope*`) takes ordinary calls only.
- While the action rules in the store, or the file that `ACTION_POLICY_PATH` names, cannot be read, actions wait instead of running, and a damaged rule holds what it names. New: `policy.action_rules.list` and `policy.action_rules.remove` for a person with the role `operator`, and the health check `action_rules`. New rules go into the file that `ACTION_POLICY_PATH` names.
- Approvals that were asked for or given before the upgrade do not count. Ask for them again.
- Arbora no longer stores the result or the error text of a connector call. Repeating a call that already ran answers `already_done: true`, not the first result. Results that an earlier version stored stay in its data; treat that data and its backups as secret.
- An approval step of a process run is an item of the approval inbox. `approvals.list` and `approvals.decide` replace `process.approvals.list`, `process.approval.decide` and the `grant_approval` action of `graph_governance`.
- A person's own confirmation on the console counts as an approval only while this person is the only one who can approve, and only within five minutes after a second factor.
- A harness plugin holds no agent files, and the `agents` list of its install record is not read. Run a registered agent through `act` with `agents.run`.
- **Action needed: `fleet.call` can no longer hold a standing authorization.** Arbora does not start while `standing_authorizations.json` has a row whose `op` is `fleet.call`; the message is `standing_authorization_invalid` and names the file and the row. Remove that row before the upgrade. If such a row is added while arbora runs, every grant in the file is revoked until the row is removed. Such a grant covered every tool of every connector. An unattended caller that needs a connector tool needs an approved plan for each call.
- **Action needed: `fleet.call` is judged by the tool it calls.** The autonomy question, the approval rule, the plan and the audit entry use the action class `fleet.call:<server>:<tool>`.
  - Trust that the engine recorded for `fleet.call` as a whole does not carry over. A tool that writes needs a confirmed plan until it has clean outcomes of its own.
  - An existing approval rule for `fleet.call` stays valid for each tool without a rule of its own. To gate one tool differently, call `approvals.rules.set` with `action_kind` set to `fleet.call:<server>:<tool>`.
  - A tool that declares neither `readOnlyHint: true` nor `destructiveHint: false` now counts as destructive and needs an approved plan; it counted as a write before. Without an approval rule for the tool or for `fleet.call` one person with the role `operator` approves each such call. Install connector versions that declare the effects of their tools to be asked less often.
- **A2A `message/send` that waits for the reply is refused before the agent runs.** It ran the agent and then refused the reply, because arbora has no reviewer for replies yet. The error is `-32004` with reason `OUTPUT_REVIEW_UNAVAILABLE`. Use `message/stream`. A send with `blocking: false` works as before. This version does not review agent replies. A reply over `message/stream`, and a task that is read after `blocking: false`, is returned without a review.
- The process identity needs three more roles: `node:write`, `identity:read` and `observe:read`.
- `arbora-identity` commands make themselves a credential for one run of at most five minutes. The service identity needs no administrator role.
- State that arbora acts on can not be written through the generic key-value and lease operations of the engine.
- `arbora-identity add-approver --even-if-one-exists` adds one more approver on the host when no present approver can approve any more. The present approvers get a message, and the audit chain records it first.
- Scheduled curation does not run in this version. `ARBORA_CURATOR_TICK_S` is `0` by default.
- A message that names its agent in `metadata.agent_id` is refused; the field is `metadata.agent_name`. It ran on the default agent before.

### Removed

- The setup code and its web route. The command `arbora-identity claim --username <name>` creates the first administrator.

### Fixed

- `a2a.federation.forward` sends a message at most once to a peer that may have received it. After a time-out it was sent up to three times, and each time could start a run on the peer. A lost answer is now `INDETERMINATE` with the message id; only a send that never reached the peer is repeated. A second call with the same idempotency key forwards nothing. When the peer answered but the reply could not be written to the topic, the error says so.
- An A2A task no longer has `null` fields, for example `artifacts` before the run has ended. The field is absent now. The A2A client of scion-sdk refused such a task and never read the reply. The metadata is unchanged, and the last page of a history or a list still says `null` for its cursor.
- The engine audit entry stores the id of the standing authorization a call used, and the called tool of a connector call. The id was collected but not stored.
- When an effect took place but its outcome could not be recorded, the `INDETERMINATE` error says so (`effect_applied`) and tells the caller not to repeat the request.
- Records that arbora writes as its process identity are sent with the scope the engine asks for.
- An A2A message over HTTP reaches the identity broker with the host's process identity instead of failing with an internal error; while no process identity is bound the call is refused.
- The brokered sign-in and the delegation of an A2A message are sent under the caller's verified claims; they failed as "Invalid params" before.
- A delegation that the engine refuses answers `DELEGATION_UNAVAILABLE` with the engine's reason instead of a server error.
- An A2A run delegates only the scopes it needs and the tool scopes that both the token and the user's engine role grant. Other scopes of the token no longer refuse the message, and a refusal names the scopes that the run needed in `required_scopes`.
- A repeated A2A message whose first try stopped after its delegation was recorded is admitted under that delegation, if it still fits the caller. It failed as "Invalid params" before.
- One caller may start 1,000 new agent runs per day over A2A. `A2A_RUNS_PER_PERSON_PER_DAY` and `A2A_RUNS_PER_SERVICE_PER_DAY` change it; a run over it answers 429 with the time to wait.
- The log line of a refused A2A message names the kind of the error and the fields, never the text of the message.
- Operations that take nested parameters work over every door. Schedule timings, preference and memory values, chat messages and server configurations were refused or failed before they reached the engine.
- A schedule timing needs every field of its form, and a refusal names the field that is missing or wrong.
- A schedule of agent runs is refused, because nothing runs its queued tasks yet.
- The check that a server configuration holds secrets only as references also covers lists.

### Security

- arbora's login is sent only to addresses that the deployment declares. Before you upgrade, make sure that the address of each connector that needs this login is the `url` of an entry under `mcpServers` in `mcp_config.json`. A connector at another address answers with `SERVICE_ADDRESS_UNDECLARED`.
- A server gets a secret reference or a login provider only when its entry in `mcp_config.json` gives it. `fleet.server.register` and `fleet.server.update` refuse any other one, and a stored server that names one is not opened. Before you upgrade, add the header, environment and login provider of each such server to its entry. A pending server is opened without its header.
- arbora's own service credential opens none of arbora's doors. A caller that uses the same client as arbora needs a client of its own.

## [0.1.12] - 2026-12-10

### Added

- The world-query family serves over the geospatial world model: viewport and usage queries, a query workspace over the stored-query methods, and schema reads with query budgets and steward-gated curation.
- The built-in agent catalog ships, so a fresh install names the agents it can run.
- Harness plugins package for npm and publish with the release; the published packages reach a deployed door by URL setting, and the local stdio door runs as the principal the harness signed in with.

### Changed

- Pins medulla 3.3.5 and scion-sdk 0.15 or later. The harness floor stays on the 6.0 line; the lock resolves meristem 6.0.2.
- The served catalog projects client-side; the catalog view and its cache are retired.

### Fixed

- Each event loop owns its own engine client, so concurrent loops no longer share one connection.
- Logged tracebacks redact exception text and drop source lines as well as messages.
- The output redactor masks secrets instead of usage counters, a sensitive token reference declares no default, and the lease runner declares its child spawn to the security scan.

## [0.1.11] - 2026-11-19

### Added

- Native sign-in advertises the scopes a client may request, including `offline_access`, so an MCP client that asks for offline access receives a durable refresh token and stays signed in past the identity provider's session limits.
- The identity provider configuration is reconciled from one declared file.
- SPARQL 1.1 Protocol and Graph Store endpoints, covered schema projections, an engine-backed finance receipt store, and connector source approvals in the fleet catalog.

### Fixed

- Sign-in scopes are passed as typed arguments.
- An expired engine session is renewed during the catalog warm-up.
- A declared destructive tool needs a plan whatever its arguments say.
- Error text and docstrings no longer name a secret storage path.

## [0.1.10] - 2026-11-12

### Changed

- Requires scion-sdk 0.10.1 or later in the 0.10 line and uses its relocated modules and single HTTP client factory, so a fresh install imports and every test module collects.

## [0.1.9] - 2026-11-09

### Changed

- Pins medulla 3.3.3, which opens stores written by medulla 2.27.10, so a deployment upgrades its existing store in place.

## [0.1.8] - 2026-11-08

- Requires medulla 3.3.0 and the scion-sdk 0.9 line; the connector, identity and state-machine contracts follow the 3.3.0 engine.

### Added
- Audio prompts the harness: chat voice notes and audio attachments, A2A and `agents.run` audio file parts, the fleet agent's A2A application and WebUI dictation all go through one modality seam (`arbora/modality/`). Audio goes to the fleet's `speech-to-text` capability through `fleet.call`, found by contract; the harness runs on the transcript; the original is kept as a `MediaAttachment` record and the `Transcript` record links to it. Typed refusals (`TRANSCRIPTION_UNAVAILABLE`, `MEDIA_TOO_LARGE`, `MEDIA_TOO_LONG`, …) and limits `ARBORA_MEDIA_MAX_BYTES` and `ARBORA_AUDIO_MAX_DURATION_S`. Image and document handlers plug into the same seam.

## [0.1.8.dev13] - 2026-11-06

## [0.1.8.dev12] - 2026-11-06

## [0.1.8.dev11] - 2026-11-05

## [0.1.8.dev10] - 2026-11-05

## [0.1.8.dev9] - 2026-11-05

## [0.1.8.dev8] - 2026-11-05

### Removed
- `AGENT_UTILITIES_TOKEN_SECRET` and `AGENT_UTILITIES_MCP_TASK_CHANNEL_SECRET` are no longer read. Set `ARBORA_TOKEN_SECRET` and `ARBORA_MCP_TASK_CHANNEL_SECRET` instead; the secret values are unchanged.
- The Codex registration test that imported the removed `scion_sdk` is deleted.

### Changed
- Genesis environments and fleet child processes set `ARBORA_DATA_DIR` and `ARBORA_CACHE_DIR` in place of `AGENT_UTILITIES_DATA_DIR` and `AGENT_UTILITIES_CACHE_DIR`, matching meristem's `ARBORA_*_DIR` directory overrides.
- Requires meristem 4.2.0, the first release that reads `ARBORA_*_DIR` and defaults its data, cache and log directories to `arbora`.

## [0.1.8.dev7] - 2026-10-30

### Removed
- The configuration resolver no longer falls back to `GRAPH_OS_CONFIG_DIR`, `AGENT_UTILITIES_CONFIG_DIR`, `~/.config/graph-os` or `~/.config/agent-utilities`, and the deprecation warning is gone. Configuration lives under `ARBORA_CONFIG_DIR` / `~/.config/arbora` only; move any files still under the old directories. The multiplexer sandbox and child-environment allowlist pass `ARBORA_CONFIG_DIR`, the venv auto-sync queue lives under `~/.local/state/arbora`, and the Genesis seed paths and environment profiles point at `~/.config/arbora` and the `meristem` data directory.

### Fixed
- Versioned data migrations run at serving start under the process authority and are recorded as `DataMigration` nodes. Migration `0001-action-decision-node-type-label` labels the `ActionDecision` rows written type-only before 0.1.8.dev5, so the action-policy ledger reads again (ARBORA-HOST-R033.2).
- An unreadable action-policy ledger is denied as `ledger_unreadable` with its cause, never as "rate limit exceeded"; the connector-pack provisioning refusal carries the policy reason (ARBORA-FLEET-R015.3).
- One label model (`record_body`) for every served-engine write; a persisted-shape gate ties writer changes to a migration (ARBORA-HOST-R033.1, ARBORA-HOST-R033.3).

## [0.1.8.dev6] - 2026-10-29

- Fleet catalog engine reads run under the Arbora process authority, so operator callers see the admitted fleet and `fleet.call` resolves its tools (ARBORA-FLEET-R026.2).
- Depends on medulla, meristem and scion-sdk 0.5.9 in place of medulla, agent-utilities and scion-sdk.

## [0.1.8.dev5] - 2026-10-25

## [0.1.8.dev4] - 2026-10-24

Fixes the gaps found by the 0.1.8.dev3 validation run.

- Requires scion-sdk 0.5.5, which declares edges on declared sources (ARBORA-FLEET-R041.15).
- A destructive `fleet.call` under a confirmed plan answers the connector's confirmation request, so the delete runs. An unconfirmed call still fails closed (ARBORA-FLEET-R015.2).
- `agents.plan_run` has a replay owner and reaches dispatch. Its step keys `plan-step:<record>:<task>:<idx>` derive from the run's own idempotency key, so a replay repeats no step effect (ARBORA-RELEASE-R003.4.11).
- `fleet.packs.status` reads a connector's engine pack status as a read (ARBORA-FLEET-R041.16).
- Explicit onboarding reads the `connector://resources` declaration and `ontology://` bodies from the SDK 0.5 pack archive. Connectors then register their ingest sources and access contracts (ARBORA-FLEET-R041.15).
- `ask` routes plain data, catalog, lineage and ownership questions to the engine planner. A raw engine method or an op that shares one word no longer wins (ARBORA-FLEET-R014.3).
- A relay read re-establishes a child session after the child restarts. The child supervisor keeps reconnecting after its first generation dies (ARBORA-FLEET-R040.2).
- A failed ingest job names its cause on the receipt, the job status and the log. A child result may be one SSE event of up to 8 MiB (ARBORA-OPS-R020.6.8).
- An `INVALID_ARGUMENT` refusal names its fields, and an engine refusal names its reason code. A prompt called without its arguments gets a refusal that names them, not `INTERNAL` (ARBORA-OPS-R009.4).

## [0.1.8.dev3] - 2026-10-24

Pre-release for the validation deploy.

- Requires medulla 2.27.6 (and its server 2.27.6), scion-sdk 0.5.4 and, for the `webui` extra, agent-webui 2.8.2.
- `agents.plan_run` steps call named governed fleet tools through the invoke pipeline, with the idempotency key `plan-step:<record>:<task>:<idx>` (ARBORA-RELEASE-R003.4.5).
- The version configuration parses `.devN` pre-release versions, so the documented bump command works on a pre-release.
- Requires the scion-sdk connector resources cutover. Onboarding reads the connector resources declaration over MCP. Change detection uses content digests and `list_changed`. No manifest file is read (ARBORA-FLEET-R041.11, ARBORA-FLEET-R041.13, ARBORA-FLEET-R041.14).

## [0.1.8.dev2] - 2026-10-23

- `fleet.prompts.list`, `fleet.prompts.get`, `fleet.resources.list` and `fleet.resources.read` work on the served gateway (ARBORA-FLEET-R040.1).
- Request verbs such as "show" no longer route a question to an op (ARBORA-FLEET-R014.2).
- Pack capture paces its requests under the connector rate limit, so a large pack onboards (ARBORA-FLEET-R041.12).

## [0.1.8.dev1] - 2026-10-23

Pre-release for acceptance on the fresh-store `platform/arbora-prerelease` Deployment.

- Requires medulla 2.27.5. Connector sources declared by a connector list, sync through the SDK sync runner as a WorkItem, and land in EG (ARBORA-OPS-R020.6).
- `ask` no longer routes a plain question to an operation that needs a missing parameter. It falls back to the engine natural-language planner (ARBORA-FLEET-R014.1).
- Catalog, lineage and source questions route through `ask` to the engine planner, and a governed source executor serves virtual-graph reads (#432).
- A connector onboards when its MCP handshake completes (#433).
- Object-valued arguments to a governed `fleet.call` write no longer end INDETERMINATE (#434).

## [0.1.7] - 2026-10-18

- Creates unique records through the atomic create operation and refuses bindings that only support upsert.
- Preserves answered inbox state, retry attempts, and original timestamps when inbound messages are replayed.
- Corrects the inbox node-label call shape. The older-store producer refusal remains under investigation; this release does not qualify fleet onboarding.

## [0.1.6] - 2026-10-18

- Corrects A2A bearer refusal and unsupported-stream responses, and preserves process authority across supported token renewal.
- Updates served HTTP client operations, memory operations, channel adapters, and alert intake.
- Bundles the local model fixture for wheel qualification and requires the published TUI client for headless acceptance.
- Repairs the release version configuration and preserves package-index dependency installation.

## [0.1.5] - 2026-10-18
- Fixed `fleet.call` from an MCP client sending a child no arguments, and a
  read-only child tool resolving as a write. The served catalog took a tool's
  input schema and annotations only from a live child probe, and the served
  path never probed. A `fleet.call`, or a `fleet.catalog.search` naming up to
  8 servers, now probes each named server once (cached, retried after 60 s).
  An unfiltered search still never sweeps the fleet.
- `fleet.call` no longer requires `idempotency_key` for a read-only child tool
  (`readOnlyHint`). For a write without a key, the key is derived from the
  verified caller, the target tool, the arguments and the MCP request
  (`mcp:<session>:<request id>`), so a retry of the same request dedupes.
- Fixed agent runs on the fleet agent running without tools and recording no
  RunEvents. The served `find`/`act` verbs are now native run tools that call
  the same invocation pipeline under the run's session. The run takes the A2A
  task id as its run id. The run event sink writes each event as a `RunEvent`
  node through the served engine's `AddNode`, plus one `tool_call` event per
  verb call that names the op and connector tool. A completed task carries
  the agent's reply as its `artifacts`.
- The Agent Card is also served at `/a2a/.well-known/agent-card.json`, next to
  the endpoint it names, so A2A clients learn `streaming: false` and use
  `message/send`.

## [0.1.4] - 2026-10-18
- Fixed `fleet.catalog.search` (INTERNAL) and `fleet.call` (UNAVAILABLE) on the
  HTTP operation API: the fleet gateway now runs each catalog read and call
  under the verified caller's own session.
- Fixed `fleet.call` to deployed connectors outliving the caller's 300 s bearer
  (INDETERMINATE). Admission re-read the whole fleet catalog (about 1 min on a
  65-server fleet) several times per call. A verified snapshot is now reused
  per read context for `ARBORA_FLEET_CATALOG_TTL_S` (default 120 s), and
  component content is reused per immutable revision.
- `ask eg.graph.NodeCount` (and any EG method without params) accepts `{}`;
  it was INVALID_ARGUMENT.
- A2A `message/send` and `agents.run` without `metadata.agent_name` run on the
  fleet's default agent (`arbora`) instead of answering 503.
- The agent run model comes from the configured `CHAT_MODELS` registry when no
  `MODEL_REGISTRY_PATH` is set.
- The served engine exposes EG WorkItems (`work_items`) on `__control__`;
  WorkItem submits send EG's typed request context and non-empty digests. A
  failed A2A run logs its cause.

## [0.1.3] - 2026-10-17
- Fixed every Keycloak service-account (client-credentials) caller being refused
  UNAUTHENTICATED on MCP verbs, the ops API and A2A. Such a token carries no
  email. The served boundary mints it as an `automated_service` actor. The
  caller projection accepted only `human`/`service`. `automated_service` is
  now a service principal. A refused caller logs its static reason.
- Fixed readiness never passing: the engine probe sent `RETURN 1 AS ok`, which
  the engine's Cypher refuses (it requires MATCH). It now sends
  `MATCH (n) RETURN n LIMIT 1`.
- `/health/ready` names the essential checks holding it down (`failing`).
- The real-boot gate now asserts `/health/ready` is 200 against the real engine.
  It also asserts that a no-email service token is an accepted caller.

## [0.1.2] - 2026-10-17
- Fixed readiness never passing on a 0.1 deployment. A fleet supervisory
  authority this release does not serve (goal rehydration, the control store,
  the worker registry: `AuthorityNotServed`) now reports `not_served` in the
  `fleet.health.v1` evidence and the readiness body. It is not applicable and
  does not gate readiness; only served authorities do. Autoscaling and
  convergence still require every authority served and healthy.
- A fleet refusal now carries the child's own error text as a redacted,
  bounded `detail` next to `server` and `tool`, so `CHILD_REFUSED` is no longer
  opaque. The real-boot gate inherits only process environment, never an
  Arbora setting leaked by an earlier test.

## [0.1.1] - 2026-10-17
- Fixed the installed wheel crash-looping at startup with `EgContractError:
  cannot read EG exclusions`: `api/registry/eg_exclusions.yaml` and
  `api/policy/default_policy.json` were not package data. Package data is now
  one extension glob per data type (`json`, `yaml`, `yml`, `toml`, `ttl`, `md`,
  `txt`) across the whole package.
- Added a release-blocking wheel boot gate. The build fails when a non-Python
  file tracked under `arbora/` is missing from the wheel. Every install leg then
  installs the wheel into a clean venv outside the source tree. There it builds
  the full operation registry and runs `arbora --help` and `--version`. The Linux x64 leg
  also runs `tests/test_real_boot.py` against the installed wheel and the
  `medulla-server` binary.
- `ArboraConfig()` accepts JSON-encoded list and mapping text from the
  environment and `config.json`. List settings still accept comma-separated
  text. Empty text is an unset setting.
- `setup-config generate` and `save_config_item` write only flat scalars:
  lists and mappings are JSON text, and unset settings are empty text. The
  runtime loader accepts every generated profile.
- `setup-config doctor --config` reads the document with the runtime loader and
  builds the configuration the way the runtime does, so the two agree.
- `arbora --help`, `-h` and `--version` answer without loading configuration or
  resolving secret references.

## [0.1.0] - 2026-09-12
- Renamed the project to **arbora** before its first release, because PyPI
  refuses `graph-os` as too similar to an existing project. The distribution,
  import package (`arbora`), console scripts (`arbora`, `arbora-*`),
  environment variables (`ARBORA_*`), configuration directory
  (`~/.config/arbora`) and repository URL change. For one release, a
  configuration file found only under the previous project's directory (or its
  `*_CONFIG_DIR` variable) and then under `~/.config/agent-utilities` is still
  read, with one deprecation warning. Spec IDs (`GRAPHOS-*`) are unchanged.
  The rename is reproducible with `scripts/rename_to_arbora.py`.
- Initial scaffold: package skeleton (`graph_os` + the six RF-ADR-009 §2 Phase 5
  submodules), `graph-os` console entry point, pre-commit suite, GitHub Actions
  release workflow, GitHub Pages skeleton (RF-ADR-009 W0 / W5-prep).
