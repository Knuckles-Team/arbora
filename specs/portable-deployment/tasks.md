# Delivery tasks and evidence

- Done: Implement typed deployment profile, preflight, doctor, release-canary and production-ops modules. Evidence: `arbora/deployment/` and `tests/deployment/`. **Source implemented; independent install and first-boot acceptance pending.**
- Open: Add and verify the fresh-checkout development path, including a disposable engine and clear optional component selection.
- Open: Complete migration of deployment modules and scripts from agent-runtime internals onto supported public ports.
- Open: Render and validate both Compose and Kubernetes profiles from one closed schema; reject plaintext secrets and floating production images.
- Open: Add positive and negative first-boot/rollback tests using provisioned CI resources and reference-only credentials.
- Open: Audit hook installation and required CI gates; make all ordinary PR gates reproducible in a cloud checkout.
- Open: Publish usage to the Arbora GitHub Pages site and link the contribution guide to this spec and a verified setup command.
- Open: Record exact commit, package hashes, CI runs, profile digests and redacted functional receipts. Then promote individual deliverables to Verified/Released/Accepted.

**Current evidence gap:** The existing source and test names establish implementation progress. They do not establish a public clean-install, profile matrix or first-boot acceptance receipt for this complete contract.

## R013 landed evidence and remaining acceptance

Evidence reconciled against [main `937d38569cef9f07abf46fd064aff98c24a33c85`](https://github.com/Knuckles-Team/arbora/commit/937d38569cef9f07abf46fd064aff98c24a33c85).
Each merge below is an ancestor of that revision. These receipts establish
bounded source and CI progress. **ARBORA-DEPLOY-R013 remains BUILDING; the
spec remains NOT_AUDITED.** The other requirements retain their existing states;
the R005 WebUI rename dependency remains separate and open.

- Done: Land Kubernetes preflight client checks:
  [PR #23](https://github.com/Knuckles-Team/arbora/pull/23),
  merge `2abb9ebb3905e2daedc3e4c5e83dc5682c13f2bd`,
  [CI 37174546666](https://github.com/Knuckles-Team/arbora/actions/runs/37174546666)
  at `7694c6eb891a23186805bc8cb62c531fc642ee5f`.
  The [preflight tests](../../tests/deployment/test_preflight.py) cover
  `dev`, `test`, `prod`, `enterprise`, validated named targets, missing
  kubectl/Helm, failed/timed-out probes and invalid profiles. Successful client
  probes leave cluster access and first boot unverified.
- Done: Land the [Kubernetes observation verifier](../../arbora/deployment/kubernetes_first_boot.py)
  and [offline tests](../../tests/deployment/test_kubernetes_first_boot.py):
  [PR #24](https://github.com/Knuckles-Team/arbora/pull/24),
  merge `0da5f7440603cd3112bf25dc091d84a9a902fb1d`,
  [CI 37175887401](https://github.com/Knuckles-Team/arbora/actions/runs/37175887401)
  at `80a4c66e071862f1335f2e3487090005f728d62e`.
  It checks ownership, rendered/observed configuration, image digests, pod
  readiness and PVCs with bounded read-only collection. Missing or mismatched
  engine/identity/administrator/secrets evidence stays blocked. Supplied
  snapshot-bound flags are not authenticated application proof:
  `acceptance` is always `not_qualified`, including when the CLI exits zero.
- Done: Land extension pull-secret references and configured TCP-port rules:
  [PR #25](https://github.com/Knuckles-Team/arbora/pull/25),
  merge `e9d99298003518d7b54f33a9854b48e471f6926c`,
  [CI 37173473826](https://github.com/Knuckles-Team/arbora/actions/runs/37173473826)
  at `7d700fc7cefca8c680bb5879cca71a1d1ff3a5e3`.
  The [Helm fixtures](../../tests/deployment/test_helm_extensions.py) cover
  unified sidecar/child and shared-engine renders, absent/configured pull
  secrets, custom/shared extension ports (including 9123), and disabled
  NetworkPolicy. The extension-port rule selects all release pods and admits
  those ports from the same namespace; external ingress peers retain only
  core ports and egress rules are unchanged. CI provisions SHA-256-verified
  Helm 4.3.0. This is render proof, not registry-pull or CNI proof.

All three cited runs passed gates (normal commit/push hooks, locked-environment
mypy and full pytest), scanner quality and wheel build. Release-tag dependency
readiness and publication were skipped. A built wheel is not an independent
installed-package or deployment acceptance receipt.

The following checks remain open and require a separately authorized
qualification environment; this documentation phase performs none of them.

- Open: **Profile matrix:** independently provision both profiles required by
  [R013](requirements.md): development on single-host Compose with none/local
  identity, and production on Kubernetes/Helm with external/local identity,
  proving each claimed mode once its owning contract is available. Record
  profile name/version and digest, chart/Compose revision, resolved render
  digest, exact release/package hashes, image digests, engine sidecar contract
  and selected secrets backend. The Kubernetes preflight names and the
  child/shared render fixtures do not substitute for this R013 profile matrix
  or its sidecar requirement.
- Open: **Readiness before traffic:** prove real engine and application readiness,
  the required first administrator/bootstrap authority and the selected
  secrets backend before admission. Missing/unhealthy engine, missing admin,
  unresolved secret reference or a failing functional probe must keep traffic
  unaccepted. Record one durable engine writer and the actual persistent volume;
  pod/TCP readiness alone is insufficient.
- Open: **Identity and default policy:** qualify the selected mode through the
  served authority described by
  [ARBORA-IDENTITY-001](../identity-access/spec.md) and its
  [requirements](../identity-access/requirements.md).
  Prove none-mode loopback/Host/Origin and exposure guards, local first-admin
  setup where selected, and external-provider sign-in and principal/scope
  mapping where selected. Prove the same default-policy allow/deny decision
  through MCP and API, with no administrative or approver authority granted to
  a service identity. Missing identity authority remains blocked; chart values,
  process health and verifier input flags cannot qualify an identity mode.
- Open: **Selected secrets:** demonstrate runtime resolution through the declared
  backend using references only, plus refusal for an absent/unresolvable
  required reference or unavailable backend. Keep values, tokens and private
  endpoints out of receipts, configuration, logs and traces.
- Open: **Real image pulls:** on the selected Kubernetes release, demonstrate a
  fresh authenticated registry pull of each selected connector/component's
  pinned image using the configured pull-secret references, and match observed
  imageIDs to the intended digests. In a disposable negative case, missing or
  invalid credentials must prevent readiness; a cached image or rendered
  Secret name is insufficient proof.
- Open: **Live CNI enforcement:** record the enforcing CNI and applied policy,
  then prove same-namespace access to configured extension TCP ports (including
  9123), denial from an unallowed namespace, and denial of unconfigured ports.
  Exercise the rule's actual release-wide pod selector. Confirm that configured
  external ingress peers retain only core-port access and that only the
  declared same-namespace, DNS and explicit extra egress paths are permitted.
  A rendered NetworkPolicy does not prove enforcement.
- Open: **Functional and recovery receipts:** follow the applicable
  [first-boot verification steps](../../arbora/skills/arbora-deployment/references/first-boot-verification.md)
  with the selected components: authenticated MCP initialization/discovery and
  an allowed call, the same API result and an unauthorized refusal, and a real
  browser sign-in/sign-out when WebUI is selected. Preserve the test contract's
  idempotent governed-action, engine persistence across restart, isolated
  restore and failed-startup/rollback evidence. Bind every redacted receipt to
  the exact profile/render/release and leave unsupported capability checks open.

## ARBORA-DEPLOY-R007 split: one console-script collision per child

ARBORA-DEPLOY-R007 is a rollup; split by code root/script per SPEC-SIZING-AND-DEPENDENCIES.md §3,
producer (meristem, which deletes its duplicate) before consumer (arbora, which already
owns the entry point).

- Done: **ARBORA-DEPLOY-R007.1** — `arbora-doctor` console-script collision. arbora already
  declares `arbora-doctor = arbora.deployment.doctor:main` on main
  ([merge `fd761d59a171c148b7f2d7d952369c3b2b1a8628`](https://github.com/Knuckles-Team/arbora/commit/fd761d59a171c148b7f2d7d952369c3b2b1a8628)).
  meristem side:
  [PR #118](https://github.com/Knuckles-Team/agent-utilities/pull/118) removes its duplicate
  `arbora-doctor = agent_utilities.deployment.doctor:main` registration (module itself
  stays; it still has real non-test importers). Open, not yet merged.
- Open: Three more of the same literal collision, found while landing R007.1, each its own child:
  `setup-config` (meristem: `agent_utilities.deployment.cli:main` vs arbora:
  `arbora.deployment.cli:main`), `arbora-venv` (`agent_utilities.deployment.venv_sync:main`
  vs `arbora.deployment.venv_sync:main`), `arbora-release-canary`
  (`agent_utilities.deployment.release_canary:main` vs `arbora.deployment.release_canary:main`),
  and `arbora-daemon` (`agent_utilities.gateway.daemon:main` vs `arbora.gateway.daemon:main`).
- Open: Full module retirement of `agent_utilities.deployment.doctor` and the rest of the agent
  runtime's deployment package remains separate, larger work (migrate its remaining non-test
  importers first): the unresolved core of ARBORA-DEPLOY-R007 proper.
owns the entry point). ARBORA-DEPLOY-R007.1 (`arbora-doctor`) is tracked separately
([meristem PR #118](https://github.com/Knuckles-Team/agent-utilities/pull/118)).

- Done: **ARBORA-DEPLOY-R007.2** — `setup-config` console-script collision.
- Done: **ARBORA-DEPLOY-R007.3** — `arbora-daemon` console script retired (ARBORA-HOST-R004).
- Done: **ARBORA-DEPLOY-R007.4** — `arbora-venv` console-script collision.
- Done: **ARBORA-DEPLOY-R007.5** — `arbora-release-canary` console-script collision.
- Done: **ARBORA-DEPLOY-R007.6** — engine_domains and graph_connections doctor checks. Evidence: `tests/deployment/test_doctor_graph.py`.

All four: arbora already declares the script on main
([merge `fd761d59a171c148b7f2d7d952369c3b2b1a8628`](https://github.com/Knuckles-Team/arbora/commit/fd761d59a171c148b7f2d7d952369c3b2b1a8628)).
meristem side: one PR removes all four duplicate registrations at once (same mechanical
change, kept to one PR pair to keep CI load down) —
[meristem PR #120](https://github.com/Knuckles-Team/agent-utilities/pull/120). Open, not
yet merged. None of the four underlying meristem modules is deleted; each still has a real
non-test importer (or, for `agent_utilities.deployment.cli`, a direct test importer and a
`python -m` invocation path), so full module retirement remains separate, larger work.

- Open: Full module retirement of `agent_utilities.deployment.cli`, `.venv_sync`,
  `.release_canary`, and `agent_utilities.gateway.daemon` remains separate, larger work (migrate
  their remaining non-test importers first): the unresolved core of ARBORA-DEPLOY-R007 proper,
  alongside `agent_utilities.deployment.doctor`'s retirement noted under R007.1.

## ARBORA-DEPLOY-R016 serving container is the in-pod host

- Done: Retire the separate daemon container and its values/schema keys; the serving container holds the host role in child and sidecar placement.
- Done: Contract test `tests/deployment/test_helm_daemon_sidecar.py` renders every placement.
- Open: Apply the manifest and record the serving container as host-lock holder.

## Decomposition children (tracked)

- Open: **ARBORA-DEPLOY-R009:** Arbora owns hosting/deployment configuration settings
- Open: **ARBORA-DEPLOY-R009.1:** Remaining scope of ARBORA-DEPLOY-R009 (slice .1): Arbora owns hosting/deployment configuration settings
- Done: **ARBORA-DEPLOY-R009.2.1:** Small-profile import footprint. Evidence: `tests/deployment/test_small_profile_footprint.py::test_cold_import_of_the_served_surface_loads_no_external_driver`.
- Done: **ARBORA-DEPLOY-R009.4:** graph_config operation core in Arbora. Evidence: `tests/mcp_server/backing/test_agent_config_admin.py`.

## ARBORA-DEPLOY-R017 engine-routed deployment placement and assembly

Order: R017.1 (placement), R017.2 to R017.5 (assembly, view, confirm, refusal), R017.6 and R017.7 (existing artifacts, in-process), R017.8 (command). Engine prerequisites: a deployment-placement question kind for `MEDULLA-DECISION-ENGINE-R046`/`R111` (name to be assigned by the engine spec) and a real `AgentAssemble` handler replacing the refusal stub. Until then R017.1 to R017.5 land only as typed refusals.

- Open: **ARBORA-DEPLOY-R017:** Deployment placement and sequencing go through the engine
- Open: **ARBORA-DEPLOY-R017.1:** Placement Decide mapping
- Open: **ARBORA-DEPLOY-R017.2:** Request assembly for a deployment task
- Open: **ARBORA-DEPLOY-R017.3:** Present the assembled graph read-only
- Open: **ARBORA-DEPLOY-R017.4:** Confirm through plan/confirm
- Open: **ARBORA-DEPLOY-R017.5:** Typed refusal while unavailable
- Open: **ARBORA-DEPLOY-R017.6:** Existing artifact per target
- Open: **ARBORA-DEPLOY-R017.7:** In-process unchanged
- Open: **ARBORA-DEPLOY-R017.8:** Thin setup-config subcommand
- Open: **ARBORA-DEPLOY-R017.9:** Checker dispatches on document shape.
- Open: **ARBORA-DEPLOY-R017.10:** Compose/Swarm literal images use the existing grammar.
- Open: **ARBORA-DEPLOY-R017.11:** Template mode accepts the required-variable form.
- Open: **ARBORA-DEPLOY-R017.12:** Resolve mode checks the supplied value.
- Open: **ARBORA-DEPLOY-R017.13:** Run the checker on the shipped Compose and Swarm files.
- Open: **ARBORA-DEPLOY-R017.14:** Helm pinned and default renders.
- Open: **ARBORA-DEPLOY-R017.15:** systemd stays refused.
- Open: **ARBORA-DEPLOY-R017.16:** Environment policy drives the check.
- Open: **ARBORA-DEPLOY-R018:** Small deployment shares one engine per host (rollup).
- Open: **ARBORA-DEPLOY-R018.1:** Engine endpoint type.
- Open: **ARBORA-DEPLOY-R018.2:** Probe before start.
- Open: **ARBORA-DEPLOY-R018.3:** Start only when absent.
- Open: **ARBORA-DEPLOY-R018.4:** Second process attaches.
- Open: **ARBORA-DEPLOY-R018.5:** Owner stands down the engine.
- Open: **ARBORA-DEPLOY-R018.6:** Remote engine skips local start.

- Open: Define and prove preserve development skill coverage (`ARBORA-DEPLOY-R010.1`) through the owning production entrypoint.

- Open: Define and prove keep deployment guidance executable and synchronized (`ARBORA-DEPLOY-R010.2`) through the owning production entrypoint.

- Open: Define and prove publish complete supported-profile instructions (`ARBORA-DEPLOY-R010.3`) through the owning production entrypoint.

- Open: Define and prove preserve original profile and first-boot obligations (`ARBORA-DEPLOY-R013.1`) through the owning production entrypoint.

- Open: Define and prove record explicit component deploy or reuse choices (`ARBORA-DEPLOY-R013.2`) through the owning production entrypoint.

- Open: Define and prove make reused components connect-only (`ARBORA-DEPLOY-R013.3`) through the owning production entrypoint.

- Open: Define and prove define the complete deployment target matrix (`ARBORA-DEPLOY-R013.4`) through the owning production entrypoint.

- Open: Define and prove bind confirmed profiles to governed deployment (`ARBORA-DEPLOY-R013.5`) through the owning production entrypoint.

- Open: Define and prove prove component choices and target profiles (`ARBORA-DEPLOY-R013.6`) through the owning production entrypoint.

- Open: Define and prove preserve reuse through engine attachment (`ARBORA-DEPLOY-R018.7`) through the owning production entrypoint.

- Open: Define and prove keep reused resources alive across host shutdown (`ARBORA-DEPLOY-R018.8`) through the owning production entrypoint.

## Additional owner requirements

- Open: `ARBORA-DEPLOY-R009.2`: Deliver every requirement in requirements.md.
- Open: `ARBORA-DEPLOY-R009.3`: Deliver every requirement in requirements.md.
- Open: `ARBORA-DEPLOY-R013.7`: Deliver every requirement in requirements.md.
- Open: `ARBORA-DEPLOY-R010.4`: Deliver every requirement in requirements.md.

## Medulla companion rows (2026-10-28)

- Open: `ARBORA-DEPLOY-R017.17`: Deliver the requirement in requirements.md.

## Row tasks

One task per active leaf row, in requirement order. A rollup parent is covered by its child rows.

- [ ] T001 ARBORA-DEPLOY-R001 Rendered workload images are digest-pinned.
- [x] T002 ARBORA-DEPLOY-R002 Executable release-qualification runbook.
- [x] T003 ARBORA-DEPLOY-R003 Pre-push hooks always run the full gate suite.
- [x] T004 ARBORA-DEPLOY-R004 mypy hook type-checks the test suite.
- [x] T005 ARBORA-DEPLOY-R005 Web UI keeps its component package name.
- [x] T006 ARBORA-DEPLOY-R006 The base dependency pins a compatible connector-SDK floor.
- [x] T007 ARBORA-DEPLOY-R007.1 arbora-doctor console-script collision resolved.
- [x] T008 ARBORA-DEPLOY-R007.2 setup-config console-script collision resolved.
- [x] T009 ARBORA-DEPLOY-R007.3 arbora-daemon console script retired.
- [x] T010 ARBORA-DEPLOY-R007.4 arbora-venv console-script collision resolved.
- [x] T011 ARBORA-DEPLOY-R007.5 arbora-release-canary is declared only by arbora.
- [x] T012 ARBORA-DEPLOY-R007.6 The Arbora doctor checks the served engine families and graph connections. Evidence: `tests/deployment/test_doctor_graph.py`.
- [ ] T013 ARBORA-DEPLOY-R008 Arbora hosts its own boundary modules.
- [x] T014 ARBORA-DEPLOY-R009.1 Arbora hosts a typed arbora.core.config_admin hosting/deployment settings module.
- [x] T015 ARBORA-DEPLOY-R009.4 Arbora owns the config administration core.
- [ ] T016 ARBORA-DEPLOY-R011 Deployment test suite passes in full.
- [x] T017 ARBORA-DEPLOY-R012 Pipelines dependency is referenced at main, never pinned.
- [x] T018 ARBORA-DEPLOY-R014 Split packages are consumed by published version range.
- [x] T019 ARBORA-DEPLOY-R015 AVX2 guard test runs on any hosted runner.
- [ ] T020 ARBORA-DEPLOY-R016 The serving container is the one in-pod host process.
- [ ] T9116 [US1] ARBORA-DEPLOY-R016.1 Give the engine 90 minutes to start and 30 minutes to stop in every deployment.
- [ ] T021 ARBORA-DEPLOY-R017.1 Placement Decide mapping.
- [ ] T022 ARBORA-DEPLOY-R017.2 Request assembly for a deployment task.
- [ ] T023 ARBORA-DEPLOY-R017.3 Present the assembled graph read-only.
- [ ] T024 ARBORA-DEPLOY-R017.4 Confirm through plan confirmation.
- [ ] T025 ARBORA-DEPLOY-R017.5 Typed refusal while a producer is unavailable.
- [ ] T026 ARBORA-DEPLOY-R017.6 Select the existing artifact per target.
- [ ] T027 ARBORA-DEPLOY-R017.7 In-process start stays unchanged.
- [ ] T028 ARBORA-DEPLOY-R017.8 Thin deploy subcommand.
- [ ] T029 ARBORA-DEPLOY-R017.9 Checker dispatches on document shape.
- [ ] T030 ARBORA-DEPLOY-R017.10 Compose and swarm literal images use the existing grammar.
- [ ] T031 ARBORA-DEPLOY-R017.11 Template mode accepts the required-variable form.
- [ ] T032 ARBORA-DEPLOY-R017.12 Resolve mode validates the given value.
- [ ] T033 ARBORA-DEPLOY-R017.13 Run the checker on the shipped Compose and swarm files.
- [ ] T034 ARBORA-DEPLOY-R017.14 Helm pinned and default renders.
- [ ] T035 ARBORA-DEPLOY-R017.15 systemd stays refused.
- [ ] T036 ARBORA-DEPLOY-R017.16 Environment policy drives the digest check.
- [x] T037 ARBORA-DEPLOY-R018.1 Engine endpoint type.
- [x] T038 ARBORA-DEPLOY-R018.2 Probe before start.
- [x] T039 ARBORA-DEPLOY-R018.3 Start only when absent.
- [x] T040 ARBORA-DEPLOY-R018.4 Second process attaches.
- [ ] T9482 ARBORA-DEPLOY-R018.10 Let the engine of an installation without sign-in admit its own user only.
- [ ] T9499 ARBORA-DEPLOY-R018.11 Give the local engine a port outside the range of outgoing connections. Size: S, 1 PR, 2 hours.
- [x] T041 ARBORA-DEPLOY-R018.5 Last client out stops the engine arbora started.
- [x] T042 ARBORA-DEPLOY-R018.6 Remote engine skips local start.
- [ ] T043 ARBORA-DEPLOY-R010.1 Development skill keeps every original topic.
- [ ] T044 ARBORA-DEPLOY-R010.2 Deployment examples stay executable and synchronized.
- [ ] T045 ARBORA-DEPLOY-R010.3 Supported-profile instructions are complete.
- [x] T046 ARBORA-DEPLOY-R013.1 Profile and first-boot obligations are retained.
- [ ] T047 ARBORA-DEPLOY-R013.2 Record explicit deploy or reuse choice per component.
- [ ] T048 ARBORA-DEPLOY-R013.3 Reused components are connect-only.
- [ ] T049 ARBORA-DEPLOY-R013.4 Deployment target matrix is complete.
- [ ] T050 ARBORA-DEPLOY-R013.5 Confirmed profiles bind to governed deployment.
- [ ] T051 ARBORA-DEPLOY-R013.6 Component choices and target profiles are proven served.
- [x] T052 ARBORA-DEPLOY-R018.7 A reused engine only attaches.
- [x] T053 ARBORA-DEPLOY-R018.8 A reused engine survives host shutdown.
- [x] T054 ARBORA-DEPLOY-R009.2.1 Small-profile import footprint.
- [ ] T055 ARBORA-DEPLOY-R009.2.2 Single image serves a capability and refusal parity matrix.
- [ ] T056 ARBORA-DEPLOY-R009.3 Deployment selection imports the approved ontology once.
- [ ] T057 ARBORA-DEPLOY-R013.7 Secrets default to the vault and the trust bundle reaches every component.
- [ ] T058 ARBORA-DEPLOY-R010.4 Complexity gate adds argument-count and try-statement rules.
- [ ] T059 ARBORA-DEPLOY-R600.1 Lock model.
- [ ] T060 ARBORA-DEPLOY-R600.2 Spawn guard behavior.
- [ ] T061 ARBORA-DEPLOY-R600.3 Lock wiring.
- [ ] T062 ARBORA-DEPLOY-R600.4 Lock refusal.
- [ ] T063 ARBORA-DEPLOY-R600.5 Lock evidence.
- [ ] T064 ARBORA-DEPLOY-R600.6 Lock hot-path proof.
- [ ] T065 ARBORA-DEPLOY-R017.17 Capacity-adjustment actuation and applied-state receipt.
- [ ] T066 ARBORA-DEPLOY-R017.18 Digest checker lives in the package.
- [ ] T067 ARBORA-DEPLOY-R017.19 Serve the placement and apply operations.
- [ ] T068 ARBORA-DEPLOY-R017.20 Publish the deployment template and its tool components.
- [ ] T069 ARBORA-DEPLOY-R017.21 Run the confirmed step graph through governed fleet calls.
- [x] T070 ARBORA-DEPLOY-R018.9 Engine pool wires the local lifecycle.
- [ ] T071 ARBORA-DEPLOY-R601 Publish deployment templates and tool components.
- [ ] T072 [US1] ARBORA-DEPLOY-R602 The deployment configuration repository holds configuration only.
- [ ] T073 [US1] ARBORA-DEPLOY-R603 Identity and application SSO provisioning is one declarative reconcile.
- [ ] T074 [US1] ARBORA-DEPLOY-R602.1 Manifest renderer becomes `arbora deploy render`. Size: M, 2 PRs, 5 hours.
- [ ] T075 [US1] ARBORA-DEPLOY-R602.2 Provisioning helpers become `arbora deploy provision`. Size: M, 2 PRs, 6 hours.
- [ ] T076 [US1] ARBORA-DEPLOY-R602.3 Acceptance runner becomes `arbora acceptance run` with declarative scenarios. Size: L, 4 PRs, 1.5 days.
- [ ] T077 [US1] ARBORA-DEPLOY-R602.4 Secret diagnostics becomes `arbora secrets diagnose`. Size: S, 1 PR, 3 hours.
- [ ] T078 [US1] ARBORA-DEPLOY-R602.5 The deploy script becomes `arbora deploy run`, an explicit state machine. Size: L, 4 PRs, 1.5 days.
- [ ] T079 [US1] ARBORA-DEPLOY-R602.6 The deployment repository drops its code. Size: M, 2 PRs, 4 hours.
- [ ] T080 [US1] ARBORA-DEPLOY-R019 One command starts a local no-auth arbora-city, and one command stops it (rollup). Size: L, 2 PRs, 1 day.
- [ ] T081 [US1] ARBORA-DEPLOY-R019.1 The local deployment page documents arbora-city. Size: S, 1 PR, 2 hours.
- [ ] T082 [US1] ARBORA-DEPLOY-R019.2 The arbora-city engine is the version the lock pins. Size: S, 1 PR, 2 hours.
- [ ] T083 [US1] ARBORA-DEPLOY-R019.3 The provisioning limit is stated, and a fresh store resets it. Size: S, 1 PR, 2 hours.
- [x] T084 [US1] ARBORA-DEPLOY-R019.4 A refusal shows its error code and message. Size: S, 1 PR, 2 hours.
- [x] T085 [US1] ARBORA-DEPLOY-R020 Content that Arbora provisions passes the pinned engine's admission (rollup). Size: L, 2 PRs, 1 day.
- [x] T086 [US1] ARBORA-DEPLOY-R020.1 Every pack class extends an engine core class. Size: M, 1 PR, 4 hours.
- [x] T087 [US1] ARBORA-DEPLOY-R020.2 Every prompt passes the engine blueprint validation. Size: M, 1 PR, 4 hours.
- [x] T088 [US1] ARBORA-DEPLOY-R020.3 CI proves provisioning into a fresh store on the pinned engine. Size: M, 1 PR, 4 hours.
- [ ] T089 [US1] ARBORA-DEPLOY-R021 Every deploy delivers the current registry manifest and proves it readable. Size: S, 1 PR, 2 hours.
- [ ] T090 [US1] ARBORA-DEPLOY-R017.22 Promote a built artifact through a governed operation. Size: M, 1 PR, 4 hours.
- [ ] T091 [US1] ARBORA-DEPLOY-R017.23 Promotion applies only after approval and records a deploy record. Size: M, 1 PR, 4 hours.
- [ ] T092 [US1] ARBORA-DEPLOY-R017.24 Hot-path proof: an agent runs CI to deploy through the door. Size: M, 1 PR, 4 hours.
- [ ] T093 [US1] ARBORA-DEPLOY-R019.5 arbora-city refuses any listener that is not loopback. Size: M, 1 PR, 4 hours.
- [x] T094 [US1] ARBORA-DEPLOY-R019.6 A ArboraCityRun is an explicit state machine with a typed refusal for each illegal edge. Size: M, 1 PR, 4 hours.
- [x] T095 [US1] ARBORA-DEPLOY-R019.7 arbora-city starts overstory with the city route on the arbora-city Arbora. Size: M, 1 PR, 4 hours.
- [x] T096 [US1] ARBORA-DEPLOY-R019.8 arbora-city onboards the fixture fleet and proves it covers the city. Size: M, 1 PR, 4 hours.
- [ ] T097 [US1] ARBORA-DEPLOY-R019.9 A scenario driver replays the scenario format through real Arbora operations and connector events. Size: M, 1 PR, 4 hours.
- [ ] T098 [US1] ARBORA-DEPLOY-R019.10 Teardown leaves no process, port or store. Size: M, 1 PR, 4 hours.
- [x] T099 [US1] ARBORA-DEPLOY-R022 An arbora-city instance profile runs the city on real infrastructure with no production data. Size: L, 2 PRs, 1 day.
- [x] T100 [US3] ARBORA-DEPLOY-R604.1 Model the service endpoint machine.
- [x] T101 [P] [US3] ARBORA-DEPLOY-R604.2 Describe the service endpoint machine in the ontology.
- [x] T102 [P] [US3] ARBORA-DEPLOY-R604.3 Check the routing rules over the endpoint entries.
- [x] T103 [US3] ARBORA-DEPLOY-R604.4 Serve the inventory check and transition operations.
- [x] T104 [P] [US3] ARBORA-DEPLOY-R604.5 Resolve inventory role references in model profiles.
- [x] T105 [P] [US3] ARBORA-DEPLOY-R604.6 Add the thin inventory subcommand.
- [x] T106 [US3] ARBORA-DEPLOY-R604.7 Prove the endpoint lifecycle served.
- [x] T107 [US3] ARBORA-DEPLOY-R604 Close the endpoint lifecycle rollup.
- [x] T108 [US1] ARBORA-DEPLOY-R019.11 Authorize arbora-city's own start-up work with one rendered action policy.
- [x] T9113 [US1] ARBORA-DEPLOY-R019.13 Let arbora-city verify an unpublished release from a loopback index. Size: S, 1 PR, 2 hours.
- [ ] T9501 [US1] ARBORA-DEPLOY-R019.14 Base connectors run for real beside the fixtures, bounded by their own settings. Size: M, 1 PR, 4 hours.
- [x] T9502 [US1] ARBORA-DEPLOY-R019.15 The base connectors are fetched once, at exact versions, without an extra step. Size: M, 1 PR, 4 hours.
- [x] T9503 [US1] ARBORA-DEPLOY-R019.16 What base connectors made goes with the run, also after a crash. Size: M, 1 PR, 4 hours.
- [ ] T9504 [US1] ARBORA-DEPLOY-R019.17 `--connect` offers the connectors of an existing Arbora through its own door. Size: M, 1 PR, 4 hours.
- [ ] T9505 [US1] ARBORA-DEPLOY-R019.18 The person signs in at the existing Arbora, and the token stays in memory. Size: M, 1 PR, 4 hours.
- [ ] T9506 [US1] ARBORA-DEPLOY-R019.19 A connected arbora-city asks for a key made for that run. Size: S, 1 PR, 2 hours.
- [ ] T9507 [US1] ARBORA-DEPLOY-R019.20 The connection to an existing Arbora is an explicit state machine. Size: S, 1 PR, 2 hours.
- [ ] T9508 [US1] ARBORA-DEPLOY-R019.21 A person may widen a bound of a base connector, and the start says so. Size: S, 1 PR, 2 hours.
- [x] T9511 [US1] ARBORA-DEPLOY-R019.22 The one line that `up` prints is a contract for scripts. Size: S, 1 PR, 2 hours.
- [ ] T9513 [US1] ARBORA-DEPLOY-R019.23 `--connect` accepts the name of a saved address. Size: S, 1 PR, 2 hours.
- [x] T9514 [US1] ARBORA-DEPLOY-R019.24 `up` succeeds only while each process that it started still runs. Size: S, 1 PR, 2 hours.
- [ ] T9515 [US1] ARBORA-DEPLOY-R019.25 One test runs arbora-city without a stand-in and makes a call to its end. Size: S, 1 PR, 2 hours.
- [ ] T9516 [US1] ARBORA-DEPLOY-R019.26 One process serves several fixture connectors. Size: M, 1 PR, 4 hours.
- [x] T9517 [US1] ARBORA-DEPLOY-R019.27 Each connector of a run answers only to the key of that run. Size: S, 1 PR, 2 hours.
- [x] T9518 [US1] ARBORA-DEPLOY-R019.28 `up` reports `Running` only when each connector can be called. Size: S, 1 PR, 2 hours.
- [ ] T9112 [US1] ARBORA-DEPLOY-R019.12 Describe the arbora-city run machine in the ontology. Size: S, 1 PR, 2 hours.
- [ ] T9009 [US1] ARBORA-DEPLOY-R605 One click provisions an environment from a host inventory (rollup). Deliver through its children.
- [ ] T9010 [US1] ARBORA-DEPLOY-R605.1 Provisioning reads the inventory and the machine facts.
  - Files: new: `arbora/deployment/provision/__init__.py`, new: `arbora/deployment/provision/inventory.py`, new: `arbora/api/ops/provision.py`, `arbora/api/ops/inventory.py`, new: `tests/api/test_provision_served.py`.
  - Types: `HostFacts` (frozen: `name: str`, `substrate: Literal["bare-metal","docker","k8s"] | None`, `environments: tuple[Literal["dev","prod"], ...]`, `cpu_millis: int`, `memory_bytes: int`, `storage_bytes: int`); `load_hosts(context, source, environment) -> tuple[HostFacts, ...]`.
  - Wire: `provision.plan` params `{inventory: {hosts_file: str} | {from_graph: true}, environment: "dev"|"prod", services: [ServiceRequest]}`; the engine returns the normalized hosts. Wire change: yes (new operation).
  - Refusal triggers: HOSTS_FILE_INVALID: the engine refused the hosts file, its `reason` (`bad_substrate` or `bad_environment` among others) and pointer are returned unchanged and the value is never echoed (declared in `arbora/api/engine_errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: pure read of one inventory; idempotency: the same inventory gives the same host list and `hosts_digest`; durability: nothing is written by this step.
  - Limits: hosts file at most 262144 bytes; at most 500 hosts; at most 100 services per plan.
  - Observability: trace event `provision_inventory_loaded` with the host count and the `hosts_digest`.
  - Security: scope `sparql:read`, the scope of `inventory.describe`, and the plan scope of R605.7; the graph read is tenant-scoped; the hosts file body is caller data and credentials in it are refused by the engine as `secret_field`.
  - Out of scope: parsing rules (medulla, MEDULLA-MACHINE-R006.1), placement (R605.2) and applying steps (R605.7).
  - Accept: `uv run pytest tests/api/test_provision_served.py -k test_the_plan_reads_the_hosts_file_and_drops_a_host_that_excludes_the_environment`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9011 [US1] ARBORA-DEPLOY-R605.2 Provisioning asks the engine one placement question.
  - Files: new: `arbora/deployment/provision/placement.py`, `arbora/a2a/engine_decide.py`, new: `tests/api/test_provision_served.py`.
  - Types: `ServiceRequest` (`name: str`, `environment: Literal["dev","prod","shared"]`, `is_engine: bool`, `cpu_millis: int`, `memory_bytes: int`, `storage_bytes: int`); `PlacementAnswer` (`plan: dict`, `certificate: str`, `why_not: dict[str, str]`, `abstained: str | None`); `ask_placement(context, hosts, services) -> PlacementAnswer`.
  - Wire: `Decide` with `question_kind` `placement_plan` and the typed param `placement_plan {graph, body: {services, partition: {exclusive_engine, reserve}}}`. Wire change: no.
  - Refusal triggers: PARTITION_INFEASIBLE: the engine abstained with `PartitionInfeasible` naming the rule, the plan is not stored (declared in `arbora/api/engine_errors.py`); PLACEMENT_INFEASIBLE: the engine abstained because no host set satisfies the budgets, the plan is not stored (declared in `arbora/api/engine_errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: one question per plan call; idempotency: the same inputs give the same sealed plan and certificate; durability: the plan is stored by R605.7 and not here.
  - Limits: at most 100 services and 500 hosts per question; the call has a 30 s deadline.
  - Observability: trace event `provision_placement_asked` with the services and hosts counts and the certificate digest.
  - Security: the call runs as the caller with scope `query:decide`; host facts are read from the caller tenant graph only.
  - Out of scope: the 0-1 program, the certificate and the abstain rules (medulla, MEDULLA-PLACEMENT-R700.7).
  - Accept: `uv run pytest tests/api/test_provision_served.py -k test_one_machine_and_three_host_fixtures_give_a_plan_and_a_host_that_excludes_dev_abstains`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9012 [US1] ARBORA-DEPLOY-R605.4 The repository step prepares the environment root.
  - Files: new: `arbora/deployment/provision/steps.py`, new: `tests/api/test_provision_served.py`.
  - Types: `RepositoryStepRequest` (`manifest_ref: str`, `environment: Literal["dev","prod"]`, `environment_root: str`, `partition_roots: dict[str, str]`, `selector: list[str]`); `WorkspaceReceipt` (`status: Literal["provisioned","partial"]`, `root: str`, `repositories: list[str]`, `worktree_root: str`); `repository_step(context, request) -> WorkspaceReceipt`.
  - Wire: governed call of the capability `workspace.prepare` with the five request fields of `RepositoryStepRequest`; the provider's declaration maps them to its own parameters. The step reads `status`, `root`, the `name` of each entry of `repositories` and `worktree_root` from the receipt, which has no credential field. A `partial` receipt fails the step. Wire change: no.
  - Refusal triggers: DEV_ROOT_OUTSIDE_PARTITION: the provider reports that the environment root lies outside the partition of the plan (declared in `arbora/api/engine_errors.py`); WORKSPACE_REMOVAL_UNPROVEN: the provider reports that a workspace removal is not proven safe (declared in `arbora/api/engine_errors.py`); CAPABILITY_UNAVAILABLE: no connector declares `workspace.prepare`, raised at preview (declared in `arbora/api/errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: steps of one host run in plan order, hosts run in parallel up to the limit of R605.7; idempotency: the step key is the plan digest plus the step id; durability: the receipt digest is written to the run record.
  - Limits: selector at most 200 repositories; the call has a 600 s deadline.
  - Observability: trace event `provision_step_done` with step id, host and receipt digest.
  - Security: the fleet call runs under the approval of R605.7 as the caller; the request carries no credential and the tenant comes from the verified context.
  - Out of scope: creating checkouts and the removal proof (the provider of `workspace.prepare`).
  - Accept: `uv run pytest tests/api/test_provision_served.py -k "test_the_repository_step_sends_manifest_root_and_selector_and_stores_only_the_receipt or test_a_plan_without_a_workspace_provider_refuses_at_preview"`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9013 [US1] ARBORA-DEPLOY-R605.5 The partition step proves the two stacks share nothing.
  - Files: new: `arbora/deployment/provision/steps.py`, `arbora/api/errors.py`, new: `tests/api/test_provision_served.py`.
  - Types: `PartitionReport` (`ports: list[int]`, `networks: list[str]`, `volumes: list[str]`, `names: list[str]`); `partition_step(context, stack_a, stack_b) -> PartitionReport`.
  - Wire: governed call of the capability `stack.partition_report` with two stack targets; the step reads the four lists of `shared` in the `partition-report/v1` answer and takes `port` from each entry of `ports`, each port once. Wire change: no.
  - Refusal triggers: PARTITION_VIOLATION: the report lists at least one shared port, network, volume or name between the two stacks (declared in `arbora/api/errors.py`); PARTITION_REPORT_TARGET_UNKNOWN: the provider does not know one of the two stack targets (declared in `arbora/api/engine_errors.py`); CAPABILITY_UNAVAILABLE: no connector declares `stack.partition_report`, raised at preview (declared in `arbora/api/errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: read only; idempotency: the same stacks give the same report; durability: the report digest is written to the run record.
  - Limits: each list at most 1000 entries; the call has a 120 s deadline.
  - Observability: trace event `provision_partition_checked` with the four counts.
  - Security: read-only fleet call as the caller; no credential in the request; reports are tenant-scoped records.
  - Out of scope: building the stacks and computing the report (the provider of `stack.partition_report`).
  - Accept: `uv run pytest tests/api/test_provision_served.py -k "test_a_shared_port_between_the_two_stacks_refuses_partition_violation or test_a_plan_without_a_partition_provider_refuses_at_preview"`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9014 [US1] ARBORA-DEPLOY-R605.6 The preflight step probes each host before any change.
  - Files: new: `arbora/deployment/provision/steps.py`, `arbora/api/errors.py`, new: `tests/api/test_provision_served.py`.
  - Types: `Preflight` (`cores: int`, `memory_bytes: int`, `free_bytes: dict[str, int]`, `runtimes: list[str]`, `unit_manager: str`, `absent: list[str]`); `preflight_step(context, host, need) -> Preflight`.
  - Wire: governed call of the capability `host.preflight` with the host name; the step reads six fields of the `provision-preflight/v1` answer: `cores`, `memory_bytes`, `free_bytes_by_mount` (into `free_bytes`, keyed by mount), the `name` of each entry of `runtimes`, `unit_manager` and `absent`, the names of the facts the host could not read; it ignores the others. Wire change: no.
  - Refusal triggers: PROVISION_PROBE_FAILED: a probed value is below the plan need of the host, a needed fact is listed under `absent`, or a required runtime or the unit manager is missing (declared in `arbora/api/errors.py`); PREFLIGHT_UNREACHABLE: the provider cannot reach the host (declared in `arbora/api/engine_errors.py`); CAPABILITY_UNAVAILABLE: no connector declares `host.preflight`, raised at preview (declared in `arbora/api/errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: one probe per host per run; idempotency: a repeat probe may differ, so the run stores the probe digest it used; durability: the digest is in the run record.
  - Limits: at most 64 mounts; the call has a 60 s deadline.
  - Observability: trace event `provision_preflight_done` with host and the list of shortfall field names.
  - Security: read-only probe as the caller; the answer holds no secret and is tenant-scoped.
  - Out of scope: remediating a shortfall and the probes themselves (the provider of `host.preflight`).
  - Accept: `uv run pytest tests/api/test_provision_served.py -k "test_a_probe_below_the_need_refuses_provision_probe_failed_naming_the_field or test_a_plan_without_a_preflight_provider_refuses_at_preview"`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9015 [US1] ARBORA-DEPLOY-R605.7 Provisioning applies the confirmed plan step by step and proves it.
  - Files: new: `arbora/deployment/provision/plan.py`, new: `arbora/deployment/provision/run.py`, new: `arbora/api/ops/provision.py`, `arbora/api/ops/registry_factory.py`, `arbora/api/errors.py`, new: `tests/api/test_provision_served.py`.
  - Types: `ProvisionPlan` (frozen: `plan_digest: str`, `hosts_digest: str`, `certificate: str`, `steps: tuple[Step, ...]`); `Step` (`id: str`, `kind: Literal["preflight","repository","partition","service"]`, `host: str`); `ProvisionRun` (`plan_digest`, `state` of the machine of `ARBORA-DEPLOY-R605.3`, `kind: Literal["provision","teardown"]`, `done: tuple[str, ...]`, `failed_step: str | None`, `receipts: dict[str, str]`).
  - Wire: operations `provision.plan` (verb ask, effect READ plus a stored plan under `Confirm.PLAN`) and `provision.apply` (verb act, effect WRITE, `Idempotency.KEY_REQUIRED`, `AuditClass.EVENT`). Wire change: yes (two operations).
  - Refusal triggers: PROVISION_PLAN_STALE: the hosts digest or the placement certificate recomputed at apply differs from the stored plan (declared in `arbora/api/errors.py`)
  - Machine: `ProvisionRun` is the machine of `ARBORA-DEPLOY-R605.3` (states `Planned`, `Previewed`, `Approved`, `Applying`, `Waiting`, `Verified`, `Failed`, `RolledBack`); this row drives its `apply` and `fail` events and checks the guard `plan_fresh` before the first step; no timeout of its own, each step has the deadline of its row.
  - Storage: the run record is one engine KV record, namespace `provision_runs`, key the plan digest, value the JSON of `ProvisionRun`. Migration: none, the namespace is new.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: one run per plan digest (a second apply of a running plan returns the running record); idempotency: apply with the same plan digest resumes after the last done step; durability: the record is written after each step.
  - Limits: at most 500 steps per plan; at most 8 hosts in parallel; the plan lease lives 3600 s.
  - Observability: counter `arbora_provision_runs_total{status}` and trace events `provision_run_started`, `provision_step_done` and `provision_run_failed`.
  - Security: `provision.apply` needs scope `fleet:control` and the plan confirmation of `ARBORA-OPS-R901`; the run and plan are tenant-scoped records; no step carries a credential.
  - Out of scope: the steps themselves (R605.4 to R605.6), service deployment details of each host and the state machine and rollback (`ARBORA-DEPLOY-R605.3`).
  - Accept: `uv run pytest tests/api/test_provision_served.py -k test_apply_runs_the_steps_in_order_stops_at_the_first_failure_and_refuses_a_stale_plan`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9016 [US1] ARBORA-DEPLOY-R605.3 The provisioning run is one explicit state machine with persisted state and typed refusals.
  - Files: new: `arbora/deployment/provision/machine.py`, `arbora/api/errors.py`, new: `tests/deployment/test_provision_machine.py`, new: `tests/ontology/test_provision_run_machine_description.py`.
  - Types: `PROVISION_EDGES: Mapping[tuple[State, Event], State]`; `transition(run: ProvisionRun, event: Event, facts: Facts) -> ProvisionRun`; `State` is the eight states of the row and `Event` is `preview`, `approve`, `apply`, `verify`, `fail`, `rollback`, `pause`, `resume`.
  - Wire: no operation of its own; the machine is driven by `provision.apply`, `provision.verify` and `provision.teardown`. Wire change: no.
  - Refusal triggers: PROVISION_TRANSITION_ILLEGAL: the pair of state and event has no edge (declared in `arbora/api/errors.py`). PROVISION_NOT_APPROVED: `approve` without the confirmed `plan_ref` (declared in `arbora/api/errors.py`). PROVISION_PLAN_STALE: the plan digest or hosts digest differs at `approve` or `apply` (declared in `arbora/api/errors.py`). PROVISION_TARGET_CONFLICT: another run of the same environment on the same hosts is `Applying` (declared in `arbora/api/errors.py`). PROVISION_ROLLBACK_UNAVAILABLE: an applied step has no recorded inverse (declared in `arbora/api/errors.py`)
  - Machine: states `Planned`, `Previewed`, `Approved`, `Applying`, `Waiting`, `Verified`, `Failed`, `RolledBack`; events `preview`, `approve`, `apply`, `verify`, `fail`, `rollback`, `pause`, `resume`; edges `E01` Planned+preview to Previewed, `E02` Previewed+approve to Approved, `E03` Approved+apply to Applying, `E04` Applying+verify to Verified, `E05` Applying+fail to Failed, `E06` Failed+rollback to RolledBack, `E07` Applying+pause to Waiting, `E08` Waiting+resume to Applying, `E09` Waiting+fail to Failed; `Verified` and `RolledBack` are terminal; guards as stated in the row.
  - Storage: the run record is one engine KV record in the namespace `provision_runs` of `ARBORA-DEPLOY-R605.7`, key the plan digest, value the JSON of `ProvisionRun`. Migration: none, the record is new with the machine.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: one run per plan digest and one `Applying` run per environment and host set; idempotency: a re-run of an `Applying` run resumes after the last applied step; durability: the state is written once per accepted event, atomically with its history entry.
  - Limits: at most 500 history entries per run; at most 500 applied steps per run.
  - Observability: counter `arbora_provision_transitions_total{event,outcome}` and trace event `provision_transition`.
  - Security: the run record is tenant-scoped and holds step ids and receipt digests only; the transition refuses a caller of another tenant as `PROVISION_RUN_UNKNOWN`.
  - Out of scope: the steps themselves (`ARBORA-DEPLOY-R605.4` to `ARBORA-DEPLOY-R605.6`), the probes (`ARBORA-DEPLOY-R605.8`) and the teardown preview (`ARBORA-DEPLOY-R605.9`).
  - Accept: `uv run pytest tests/deployment/test_provision_machine.py`.
  - Docs: n/a: the operations and their refusals are documented by the generated registry and these rows
- [ ] T9017 [US1] ARBORA-DEPLOY-R605.8 Verification probes decide `Verified`.
  - Files: new: `arbora/deployment/provision/probes.py`, `arbora/api/errors.py`, new: `tests/deployment/test_provision_probes.py`.
  - Types: `ProbeResult` (frozen: `probe: str`, `host: str`, `verdict: Literal["pass","fail","skipped"]`, `reason: str | None`); `run_probes(context, run) -> tuple[ProbeResult, ...]`.
  - Wire: operation `provision.verify` (verb ask, effect READ, scope `ops:read`). Wire change: yes (one operation).
  - Refusal triggers: PROVISION_RUN_UNKNOWN: the run id names no run of the caller's tenant (declared in `arbora/api/errors.py`). PROVISION_PROBE_FAILED: a probe that applies did not pass (declared in `arbora/api/errors.py`)
  - Machine: n/a: the row drives the `E04` edge of `ARBORA-DEPLOY-R605.3` and holds no machine of its own.
  - Storage: no stored state of its own; a result is written to the run history of `ARBORA-DEPLOY-R605.3`. Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: probes of one run run in parallel and read only; idempotency: a repeated call returns the current verdicts and changes nothing unless every probe passes; durability: the verdicts are written to the run history.
  - Limits: nine probes per host; each probe has a 30 s deadline; at most 8 hosts in parallel.
  - Observability: counter `arbora_provision_probe_total{probe,verdict}` and trace event `provision_probe_done`.
  - Security: the call needs scope `ops:read`; a run of another tenant is `PROVISION_RUN_UNKNOWN`; a result names a probe and a host and never a value.
  - Out of scope: starting or repairing anything: a failed probe leaves the run `Failed`; repair is a new plan.
  - Accept: `uv run pytest tests/deployment/test_provision_probes.py`.
  - Docs: n/a: the operations and their refusals are documented by the generated registry and these rows
- [ ] T9018 [US1] ARBORA-DEPLOY-R605.9 Teardown removes one environment and proves the other is untouched.
  - Files: `arbora/api/errors.py`, new: `tests/api/test_provision_teardown.py`.
  - Types: `TeardownRequest` (frozen: `environment: Literal["dev","prod"]`, `keep_data: bool`); the run record gains `kind: Literal["provision","teardown"]` as in `ARBORA-DEPLOY-R605.3`.
  - Wire: operation `provision.teardown` (verb act, effect ADMIN, `Confirm.PLAN`, `Idempotency.KEY_REQUIRED`, `AuditClass.EVENT`). Wire change: yes (one operation).
  - Refusal triggers: PROVISION_TEARDOWN_REFUSED: removing `prod` data without the destructive confirmation, or a host that still carries a `build` placement of the other environment (declared in `arbora/api/errors.py`). PROVISION_ROLLBACK_UNAVAILABLE: a rollback was asked of a teardown run (declared in `arbora/api/errors.py`)
  - Machine: n/a: the row runs the machine of `ARBORA-DEPLOY-R605.3` with `kind` `teardown` and adds no state.
  - Storage: no stored state of its own; the teardown run is a `ProvisionRun` record. Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: one teardown per environment and host set; idempotency: a second teardown reports that nothing remains and a failed one repeats nothing it removed; durability: the record is written after each step.
  - Limits: at most 500 steps per teardown; the preview lists every object to remove.
  - Observability: counter `arbora_provision_teardown_total{environment,outcome}` and trace event `provision_teardown_done`.
  - Security: the call needs scope `fleet:control` and the plan confirmation of `ARBORA-OPS-R901`; `prod` data removal needs the one destructive-operation confirmation of the door; the run is tenant-scoped.
  - Out of scope: removing the runtime of a host and removing both environments in one call (two calls, two previews).
  - Accept: `uv run pytest tests/api/test_provision_teardown.py`.
  - Docs: n/a: the operations and their refusals are documented by the generated registry and these rows
- [ ] T9019 [US1] ARBORA-DEPLOY-R605.10 Wiring: the four operations are registered and the command is thin.
  - Files: `arbora/api/ops/registry_factory.py`, `arbora/console.py`, new: `tests/api/test_provision_registered.py`, new: `tests/deployment/test_provision_cli.py`.
  - Types: `register_provision_ops(registry) -> None`; the command `arbora deploy provision plan|apply|verify|teardown`.
  - Wire: the four operations of the rows `ARBORA-DEPLOY-R605.7`, `ARBORA-DEPLOY-R605.8` and `ARBORA-DEPLOY-R605.9`. Wire change: no (the operations are declared by their own rows).
  - Refusal triggers: none: the row adds no refusal; the command maps a refusal to exit code 1 and a bad argument to exit code 2
  - Machine: n/a: no machine, the row only registers operations.
  - Storage: no stored state. Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: registration runs once at startup; idempotency: registering twice is refused by the registry; durability: n/a.
  - Limits: 4 operations registered; the command holds 0 lines of logic.
  - Observability: trace event `provision_ops_registered`; the operations carry the metrics of their rows.
  - Security: the command carries the caller's credentials to the door and authorizes nothing itself; every operation is tenant-scoped by its own row.
  - Out of scope: the logic of the operations and any new operation family.
  - Accept: `uv run pytest tests/api/test_provision_registered.py tests/deployment/test_provision_cli.py`.
  - Docs: n/a: the operations and their refusals are documented by the generated registry and these rows
- [ ] T9224 [US1] ARBORA-DEPLOY-R605.11 One approval starts the whole run, and a step with a lasting consequence stops for its own.
  - Files: new: `arbora/deployment/provision/plan.py`, new: `arbora/deployment/provision/run.py`, new: `arbora/deployment/provision/machine.py`, new: `tests/api/test_provision_served.py`.
  - Types: `StepClass = Literal["ordinary","removes_data","changes_access","rotates_credentials","no_inverse"]`; `step_class(step: Step, effects: Mapping[str, str]) -> StepClass`; `Step` gains `step_class: StepClass`, `consequence: str` and `inverse: str | None`; `ProvisionRun` gains `waiting_step: str | None` and `waiting_action_id: str | None`.
  - Wire: the preview and the run answer carry the step fields and `waiting_step`. Wire change: no (the operations are new).
  - Refusal triggers: PROVISION_NOT_APPROVED: `resume` with no approved action for the waiting step; PROVISION_ROLLBACK_UNAVAILABLE: an applied step has no recorded inverse (declared in `arbora/api/errors.py`).
  - Machine: the edges `E07` to `E09` of `ARBORA-DEPLOY-R605.3`.
  - Storage: the run record of `ARBORA-DEPLOY-R605.7`. Migration: none.
  - Flags: no feature flag and no setting.
  - Semantics: concurrency: one waiting step per run; idempotency: a repeated apply answers the same waiting step; durability: the state is written before the action is proposed.
  - Limits: the waiting time of the governed kind; at most 500 steps per plan.
  - Observability: trace events `provision_step_waiting` and `provision_step_resumed` with the step class.
  - Security: the approval names one step, one host and one consequence; the answer holds no credential.
  - Out of scope: the host steps (`ARBORA-DEPLOY-R612`, `ARBORA-DEPLOY-R613`).
  - Accept: `uv run pytest tests/api/test_provision_served.py -k lasting_consequence`.
  - Docs: n/a: the operations are documented by the generated registry and these rows
- [ ] T9200 [US5] ARBORA-DEPLOY-R610 Deliver the fleet rollout through its children.
- [ ] T9201 [US5] ARBORA-DEPLOY-R610.1 render the fleet as one manifest and serve the plan; bind `tests/api/test_fleet_rollout_served.py::test_the_plan_names_digests_changes_and_blocked_connectors` (planned).
- [ ] T9202 [US5] ARBORA-DEPLOY-R610.2 apply the rollout in waves with one probe for each connector; bind `tests/api/test_fleet_rollout_served.py::test_waves_start_with_one_and_each_connector_is_proved` (planned).
- [ ] T9203 [US5] ARBORA-DEPLOY-R610.3 roll a failed wave back; bind `tests/api/test_fleet_rollout_served.py::test_a_failed_probe_returns_the_wave_and_stops_the_run` (planned).
- [ ] T9204 [US5] ARBORA-DEPLOY-R610.4 register the rollout operations; bind `tests/api/test_fleet_rollout_registered.py::test_three_operations_with_effects_and_a_thin_command` (planned).
- [ ] T9205 [US5] ARBORA-DEPLOY-R610.5 prove the rollout through the served operations; bind `tests/integration/test_fleet_rollout_hot_path.py::test_deploy_upgrade_and_failed_upgrade` (planned).
- [ ] T9206 [US6] ARBORA-DEPLOY-R611 Deliver the expansion flow through its children.
- [ ] T9207 [US6] ARBORA-DEPLOY-R611.1 write the expansion machine; bind `tests/deployment/test_expansion_machine.py::test_every_edge_and_every_illegal_pair` (planned).
- [ ] T9208 [US6] ARBORA-DEPLOY-R611.2 check the overlap, confirm the brief and build; bind `tests/api/test_expansion_served.py::test_a_covered_system_stops_and_an_uncovered_one_reaches_a_gated_branch` (planned).
- [ ] T9209 [US6] ARBORA-DEPLOY-R611.3 wait for the approved release; bind `tests/api/test_expansion_served.py::test_only_the_release_of_the_approved_commit_continues` (planned).
- [ ] T9210 [US6] ARBORA-DEPLOY-R611.4 deploy, onboard and propose; bind `tests/api/test_expansion_served.py::test_the_connector_serves_and_its_agents_wait_for_acceptance` (planned).
- [ ] T9211 [US6] ARBORA-DEPLOY-R611.5 register the operations and prove the flow; bind `tests/integration/test_expansion_hot_path.py::test_connect_to_a_fixture_system` (planned).
- [ ] T9212 [US7] ARBORA-DEPLOY-R612 Deliver the host onboarding through its children.
- [ ] T9213 [US7] ARBORA-DEPLOY-R612.1 prove the host; bind `tests/api/test_host_add_served.py::test_only_the_declared_machine_is_taken_in` (planned).
- [ ] T9214 [US7] ARBORA-DEPLOY-R612.2 prepare the host; bind `tests/api/test_host_add_served.py::test_only_missing_parts_are_added_and_each_step_has_an_inverse` (planned).
- [ ] T9215 [US7] ARBORA-DEPLOY-R612.3 join the host; bind `tests/api/test_host_add_served.py::test_the_join_credential_lives_for_one_join` (planned).
- [ ] T9216 [US7] ARBORA-DEPLOY-R612.4 equip the host; bind `tests/api/test_host_add_served.py::test_remote_reach_is_off_unless_the_host_entry_allows_it` (planned).
- [ ] T9217 [US7] ARBORA-DEPLOY-R612.5 suggest moves for the new host; bind `tests/api/test_host_add_served.py::test_moves_are_suggested_and_nothing_moves` (planned).
- [ ] T9218 [US7] ARBORA-DEPLOY-R612.6 register the operations and prove the flow; bind `tests/integration/test_host_add_hot_path.py::test_add_a_host_and_undo_a_failed_run` (planned).
- [ ] T9219 [US8] ARBORA-DEPLOY-R613 Deliver the host rebuild through its children.
- [ ] T9220 [US8] ARBORA-DEPLOY-R613.1 prove the rebuilt host; bind `tests/api/test_host_rebuild_served.py::test_the_same_hardware_with_a_new_pin_keeps_its_record` (planned).
- [ ] T9221 [US8] ARBORA-DEPLOY-R613.2 restore the role; bind `tests/api/test_host_rebuild_served.py::test_data_is_restored_from_a_named_backup_or_named_as_lost` (planned).
- [ ] T9222 [US8] ARBORA-DEPLOY-R613.3 prove the rebuild; bind `tests/integration/test_host_rebuild_hot_path.py::test_a_wiped_host_returns_with_its_role` (planned).
- [ ] T9223 [US9] ARBORA-DEPLOY-R614 package the help plan and prove it; bind `tests/integration/test_remote_help_hot_path.py::test_help_ends_with_a_closed_session_and_a_content_free_report` (planned).
- [x] T9225 [US1] ARBORA-DEPLOY-R615 Make the backup command fit the engine.
- [ ] T9484 [US1] ARBORA-DEPLOY-R615.1 Let an installation without sign-in make a backup.
  - Files: `arbora/deployment/production_ops.py`, new: `tests/integration/test_production_backup.py`.
  - Outcome: The test must run the command against the real engine of the pinned version, restore the bundle and compare the counts.
  - Refusal triggers: BACKUP_INCOMPLETE.
  - Accept: `pytest tests/integration/test_production_backup.py::test_the_backup_command_ends_with_a_complete_bundle -q`.
- [ ] T9227 [US1] ARBORA-DEPLOY-R605.13 Check every setting first.
  - Files: new: `arbora/deployment/up.py`, new: `tests/deployment/test_deploy_up.py`.
  - Outcome: The test must leave out three settings, misspell one, and find all four in one answer and no change on the target.
  - Refusal triggers: SETTINGS_INCOMPLETE.
  - Accept: `pytest tests/deployment/test_deploy_up.py::test_every_missing_setting_is_named_before_the_first_step -q`.
- [ ] T9229 [US1] ARBORA-DEPLOY-R605.15 Prove the repetition.
  - Files: new: `arbora/deployment/up.py`, new: `tests/deployment/test_deploy_up.py`.
  - Outcome: The test must take digests of the target before and after a second run, change one setting by hand and run again.
  - Refusal triggers: n/a: the row states no refusal.
  - Accept: `pytest tests/deployment/test_deploy_up.py::test_a_second_run_changes_nothing_and_names_a_difference -q`.
- [ ] T9226 [US1] ARBORA-DEPLOY-R605.12 Add the one command.
  - Files: new: `arbora/deployment/up.py`, new: `tests/deployment/test_deploy_up.py`.
  - Outcome: The test must run the command on an empty target, sign in, run it with a newer version, and read the same data.
  - Refusal triggers: DEPLOYMENT_FILE_INVALID, PROVISION_TARGET_CONFLICT.
  - Accept: `pytest tests/deployment/test_deploy_up.py::test_one_command_installs_upgrades_and_repeats -q`.
- [ ] T9228 [US1] ARBORA-DEPLOY-R605.14 Declare identity and secrets.
  - Files: new: `arbora/deployment/up.py`, new: `tests/deployment/test_deploy_up.py`.
  - Outcome: The test must start with an empty identity provider and an empty secret store, run twice, and search all output for the values.
  - Refusal triggers: SECRET_NOT_PROVIDED, IDENTITY_DRIFT.
  - Accept: `pytest tests/deployment/test_deploy_up.py::test_an_empty_identity_provider_gets_exactly_the_declared_roles -q`.
- [ ] T9230 [US1] ARBORA-DEPLOY-R605.16 Bring back the last version.
  - Files: new: `arbora/deployment/up.py`, new: `tests/deployment/test_deploy_up.py`.
  - Outcome: The test must break an upgrade at each step and read the data of before from the old version.
  - Refusal triggers: BACKUP_INCOMPLETE, ROLLBACK_FAILED.
  - Accept: `pytest tests/deployment/test_deploy_up.py::test_a_failed_upgrade_serves_the_old_version_and_data -q`.
- [ ] T9231 [US1] ARBORA-DEPLOY-R605.17 Make the defaults safe.
  - Files: new: `arbora/deployment/up.py`, new: `tests/deployment/test_deploy_up.py`.
  - Outcome: The test must deploy with defaults, call every open address without a sign-in, and try each weakening setting.
  - Refusal triggers: INSECURE_SETTING.
  - Accept: `pytest tests/deployment/test_deploy_up.py::test_the_defaults_open_nothing_without_sign_in -q`.
- [ ] T9232 [US1] ARBORA-DEPLOY-R605.18 Use an existing claim.
  - Files: `deploy/helm/arbora`, new: `tests/deployment/test_chart_operations.py`.
  - Outcome: The test must render with and without a named claim and remove the installation.
  - Refusal triggers: n/a: the row states no refusal.
  - Accept: `pytest tests/deployment/test_chart_operations.py::test_a_named_claim_is_used_and_none_is_made -q`.
- [ ] T9233 [US1] ARBORA-DEPLOY-R605.19 Share the socket folder.
  - Files: `deploy/helm/arbora`, new: `tests/deployment/test_chart_operations.py`.
  - Outcome: The test must connect as the helper and as another user, and render the default.
  - Refusal triggers: INSECURE_SETTING.
  - Accept: `pytest tests/deployment/test_chart_operations.py::test_only_the_named_helper_reaches_the_socket -q`.
- [ ] T9234 [US1] ARBORA-DEPLOY-R605.20 Schedule the backup.
  - Files: `deploy/helm/arbora`, new: `tests/deployment/test_chart_operations.py`.
  - Outcome: The test must run the job more often than the number of kept bundles, damage one bundle and leave out the key.
  - Refusal triggers: BACKUP_KEY_MISSING, BACKUP_INCOMPLETE.
  - Accept: `pytest tests/deployment/test_chart_operations.py::test_a_scheduled_bundle_is_encrypted_compared_and_counted -q`.
- [ ] T9235 [US1] ARBORA-DEPLOY-R605.21 Set up at the installation.
  - Files: `deploy/helm/arbora`, new: `tests/deployment/test_chart_operations.py`.
  - Outcome: The test must install on an empty store, sign in, run again, and run with another administrator in the file.
  - Refusal triggers: SETTINGS_INCOMPLETE, SETUP_OWNER_CONFLICT.
  - Accept: `pytest tests/deployment/test_chart_operations.py::test_an_empty_store_is_set_up_once -q`.
- [ ] T9236 [US1] ARBORA-DEPLOY-R605.22 Give the engine its settings.
  - Files: `deploy/helm/arbora`, new: `tests/deployment/test_chart_operations.py`.
  - Outcome: The test must render one setting, one file and one secret for each container.
  - Refusal triggers: SETTINGS_INCOMPLETE.
  - Accept: `pytest tests/deployment/test_chart_operations.py::test_a_setting_of_the_engine_reaches_only_the_engine -q`.
- [ ] T9237 [US1] ARBORA-DEPLOY-R603.1 Remove undeclared roles.
  - Files: `arbora/identity/declaration_reconcile.py`, new: `tests/identity/test_reconcile_removal.py`.
  - Outcome: The test must confirm a list, refuse it, name a foreign role, the last administrator and a login without one right.
  - Refusal triggers: IDENTITY_RIGHTS_INCOMPLETE, LAST_ADMINISTRATOR.
  - Accept: `pytest tests/identity/test_reconcile_removal.py::test_only_the_confirmed_list_is_removed -q`.
