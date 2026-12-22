# ARBORA-DEPLOY — Portable Arbora development and deployment

Part: arbora.deploy.portable — Portable deployment

**Owner:** arbora. **Requirement IDs:** ARBORA-DEPLOY-R001, ARBORA-DEPLOY-R002, ARBORA-DEPLOY-R003, ARBORA-DEPLOY-R004, ARBORA-DEPLOY-R005, ARBORA-DEPLOY-R006, ARBORA-DEPLOY-R007, ARBORA-DEPLOY-R008, ARBORA-DEPLOY-R009, ARBORA-DEPLOY-R010, ARBORA-DEPLOY-R011, ARBORA-DEPLOY-R012, ARBORA-DEPLOY-R013, ARBORA-DEPLOY-R014. **Delivery:** implemented in part; **acceptance:** pending. The existing deployment utilities are real source, but a clean contributor install, all profile variants and first-boot proof are not accepted here.

## State legend

`Proposed` = contract ready to build; `Implemented` = source exists; `Verified` = identified commit passes the specified tests; `Released` = that exact commit and package are published; `Accepted` = an independently provisioned environment passes first boot, identity and recovery checks. Status is per deliverable, and failed or unavailable evidence cannot be inferred as passing.

## Contributor outcome

An external contributor can clone only Arbora, install published dependencies, run deterministic unit and contract gates, and provision a disposable development instance using documented commands. A maintainer can apply an explicit, reviewable configuration to a single-host container environment or Kubernetes. Neither path assumes a pre-existing private cluster, credentials, namespace, sibling checkout, or local inventory. The public GitHub Pages site explains operator usage; this repository's `specs/` holds the build contract.

## Required behavior

1. **Profiles.** A versioned profile explicitly selects target, release, runtime, writable paths, configuration, secret references, network, identity and validation. Unknown/missing keys fail with exact section/key diagnostics. Named environments are data, not a code enum. No plaintext secret enters a profile, log or receipt.
2. **Development path.** Core source tests use installed package APIs and in-process fakes. A disposable development profile can launch Arbora and the graph engine with local or disabled identity only under loopback and explicit acknowledgement, followed by creation of the first administrator where the mode requires one. Optional WebUI, connector and external identity dependencies are selected explicitly.
3. **Production path.** A single-host Compose profile and Kubernetes profile use pinned image digests, writable mounts, read-only root where supported, reference-based secrets and readiness/functional checks. Identity mode and policy defaults are explicit; a missing secret or unsupported posture blocks apply. An engine sidecar or separately declared engine endpoint supplies the durable authority. No second graph or mirrored database is implied.
4. **One installer and doctor.** `setup-config`, `arbora-doctor`, `arbora-release-canary` and `arbora-production-ops` are the current Arbora-owned entrypoints. They share configuration rules and produce bounded, privacy-safe diagnostic results. Former agent-runtime deployment copies and duplicate scripts are retired after behavior parity.
5. **Release evidence.** Build a wheel, install it in a fresh environment and validate entrypoints, graph engine binary/client compatibility, exact package versions, configuration schema, and sample first-boot operations. A source-only success is distinct from a package or runtime success.
6. **Cloud PR compatibility.** Required PR checks provision everything they need from published packages, fixture data or disposable local containers. A live private environment is a separate post-release acceptance tier, never a prerequisite for a remote contributor's ordinary PR. Hook execution must be real and discoverable; a missing hook or pointing to a nonexistent config fails a CI audit.

## Acceptance examples

- A fresh clone on a supported Python version runs `uv sync --extra test`, unit/contract checks, package build and wheel-import smoke with no sibling checkout.
- The disposable profile reaches readiness and serves one authorized read, one denied read and one idempotent governed action. Resulting receipts name release and contract digests.
- A missing secret, unrecognized profile key, non-writable runtime path, unpinned production image, absent engine contract, unsafe identity mode or failed functional check stops apply before claiming success.
- Recovery from failed startup and rollback to a prior pinned release preserve durable state and report the exact reason. No action log includes a token or private endpoint.
- Every required gate has a portable CI execution path. External-integration probes remain available in a separate opt-in workflow with recorded environment identity.

Requirement IDs are defined in [requirements.md](requirements.md); delivery state per ID is in `status.json`.

## Confirmed deployment choices and guidance

R013 adds explicit per-component deploy or reuse choices and a complete target and privilege matrix.
R018 keeps reused engines connect-only across startup, retry and shutdown.
R010 binds deployment guidance to supported profiles and both actual MCP transport entrypoints.
Existing profile, first-boot and engine lifecycle acceptance remains required in full.
The new target and no-effect reuse scenarios have not been run.

## Additional owner requirements

- `ARBORA-DEPLOY-R009.2`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-DEPLOY-R009.4`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-DEPLOY-R009.3`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-DEPLOY-R013.7`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-DEPLOY-R010.4`: Owner scope and complete acceptance are defined in requirements.md.

## User Scenarios & Testing

### User Story 1 - A contributor installs and tests from a clean clone (Priority: P1)

An external contributor clones only this repository and runs the documented gates without any private environment.

**Acceptance Scenarios**:

1. **Given** a fresh clone on a supported Python version, **When** the contributor runs `uv sync --extra test` and `uv run pytest tests/deployment`, **Then** the deployment tests pass with no sibling checkout.
2. **Given** an installed wheel in a new environment, **When** the contributor runs `arbora-release-canary --json`, **Then** the canary reports the console entry points resolved to Arbora and exits 0.

### User Story 2 - A maintainer applies a profile (Priority: P2)

A maintainer applies a reviewed profile to a single-host container environment or to Kubernetes.

**Acceptance Scenarios**:

1. **Given** a profile with digest-pinned images and reference-only secrets, **When** the maintainer runs `setup-config environments validate <name>`, **Then** the profile loads and validates.
2. **Given** a profile with a tagged image or an unknown key, **When** the same command runs, **Then** it refuses with the section and key and applies nothing.

### User Story 3 - An operator moves a service endpoint through its lifecycle (Priority: P3)

An operator drains, replaces or retires a service endpoint, such as an embedding model server. Arbora refuses any move that leaves a role without a serving endpoint.

**Acceptance Scenarios**:

1. **Given** an inventory with one serving primary embedder, **When** the operator runs `setup-config inventory transition <host> <service> drain`, **Then** Arbora refuses `ROUTING_RULE_BROKEN` and the file stays unchanged.
2. **Given** a planned second embedder, **When** the operator sends `deploy` and then `verify`, **Then** the entry is `serving` with the date of the move, and every comment stays.
3. **Given** a model profile with `inventory://embedder/primary`, **When** Arbora loads its configuration, **Then** it uses the endpoint of the serving primary.

### User Story 4 - An operator provisions dev and prod from a host inventory in one step (Priority: P1)

The operator approves one list of digests. The fleet then runs exactly these digests, and a bad release goes back by itself.
An operator gives an inventory of hosts, one machine or several, bare metal, docker or k8s, and asks for a development environment, a production instance or both. Arbora previews the placement, applies it after approval, verifies it and can remove one environment without touching the other.

**Acceptance Scenarios**:

1. **Given** seven connectors to upgrade, **When** the operator approves the plan, **Then** one connector is upgraded and proved first, and the others follow in waves of at most five.
2. **Given** a connector that does not answer after its upgrade, **When** its wave ends, **Then** the wave runs its earlier digests and no later wave starts.
1. **Given** one machine that may run both environments, **When** the operator plans `both`, **Then** the preview shows two engines on disjoint partitions and nothing is written.
2. **Given** an approved plan, **When** the hosts changed since the preview, **Then** apply refuses `PROVISION_PLAN_STALE` and runs no effect.
3. **Given** an applied plan, **When** every probe passes, **Then** the run is `Verified`; a failed probe leaves it `Failed` and names the probe.
4. **Given** a verified pair of environments, **When** the operator tears down `dev`, **Then** the removal proof passes and the `prod` probes still pass.

### User Story 6 - A person connects a new system without editing a file (Priority: P2)
- A host that declares only `prod` never takes a `dev` role; the plan names the host in `why_not`.
- A re-run of an interrupted apply resumes after the last applied step and repeats none.

The person names a system. The flow ends with a served connector and proposals for its agents.
**Acceptance Scenarios**:
1. **Given** a system that a connector covers, **When** the person asks for it, **Then** the answer names that connector and nothing is built.
2. **Given** a built connector, **When** no person has released it, **Then** nothing is published and nothing is deployed.
### User Story 7 - An operator adds a host (Priority: P1)
The operator enters a host once. Arbora proves its identity, shows each change and takes it in.
**Acceptance Scenarios**:
1. **Given** a host key that differs from the fingerprint, **When** the run starts, **Then** it refuses `HOST_KEY_MISMATCH` and changes nothing.
2. **Given** a host entry without `remote_reach`, **When** the run ends, **Then** no remote-desktop client is installed.
### User Story 8 - A wiped host comes back (Priority: P2)
The operator reinstalls the operating system and approves one plan. The host has its role again.
**Acceptance Scenarios**:
1. **Given** a service with no backup, **When** the plan is shown, **Then** it says `no_backup`, and the service starts only after its own confirmation.
### User Story 9 - A person gets remote help (Priority: P2)
The person at the host sees who asks and agrees, and the session always ends.
**Acceptance Scenarios**:
1. **Given** a sleeping host, **When** the owner approves the wake and the person at the host agrees, **Then** the help runs and the report names each change.
### User Story 5 - An operator deploys or upgrades the connector fleet (Priority: P1)
### Edge Cases

- A missing secret reference, an unwritable runtime path or an unsafe identity mode stops apply before any process launches.
- A second host process on the same engine endpoint attaches and never starts a second engine.
- A pre-push shim whose configuration path was relocated fails loudly instead of passing.
- An inventory edited by hand between preview and apply refuses `INVENTORY_STALE` and writes nothing.
- An endpoint transition from a terminal state refuses `ENDPOINT_TRANSITION_ILLEGAL`.

## Requirements

- **FR-610**: The fleet is deployed and upgraded from released digests in proved waves with a rollback. Rows: `ARBORA-DEPLOY-R610`, `ARBORA-DEPLOY-R610.1`, `ARBORA-DEPLOY-R610.2`, `ARBORA-DEPLOY-R610.3`, `ARBORA-DEPLOY-R610.4`, `ARBORA-DEPLOY-R610.5`.
- **FR-611**: A new system is connected in one flow in which a person confirms the brief and the release. Rows: `ARBORA-DEPLOY-R611`, `ARBORA-DEPLOY-R611.1`, `ARBORA-DEPLOY-R611.2`, `ARBORA-DEPLOY-R611.3`, `ARBORA-DEPLOY-R611.4`, `ARBORA-DEPLOY-R611.5`.
- **FR-612**: A host is proved, prepared, joined and equipped in one approved run. Rows: `ARBORA-DEPLOY-R612`, `ARBORA-DEPLOY-R612.1`, `ARBORA-DEPLOY-R612.2`, `ARBORA-DEPLOY-R612.3`, `ARBORA-DEPLOY-R612.4`, `ARBORA-DEPLOY-R612.5`, `ARBORA-DEPLOY-R612.6`.
- **FR-613**: A wiped host gets its role back, and lost data is named. Rows: `ARBORA-DEPLOY-R613`, `ARBORA-DEPLOY-R613.1`, `ARBORA-DEPLOY-R613.2`, `ARBORA-DEPLOY-R613.3`.
- **FR-614**: Remote help is one plan with approval and consent. Rows: `ARBORA-DEPLOY-R614`.

## Success Criteria

- **SC-610**: 0 connectors run a digest that is not in an approved plan. Rows: `ARBORA-DEPLOY-R610.2`, `ARBORA-DEPLOY-R610.3`.
- **SC-611**: 0 releases and 0 deployments happen in an expansion without a person's own call. Rows: `ARBORA-DEPLOY-R611.3`, `ARBORA-DEPLOY-R611.5`.
- **SC-612**: A failed host run leaves 0 parts that it added. Rows: `ARBORA-DEPLOY-R612.2`, `ARBORA-DEPLOY-R612.6`.
- **SC-613**: 100 percent of the data sets of a rebuilt host are restored from a named backup or named as lost. Rows: `ARBORA-DEPLOY-R613.2`.
- **SC-614**: 0 reports hold screen content, and 0 sessions stay open after the plan. Rows: `ARBORA-DEPLOY-R614`.

## Assumptions

- The graph engine is the only durable authority; no profile implies a second store.
- Optional components (web UI, connectors, external identity) are selected explicitly and are absent from the core path.
- The host inventory is operator configuration, not a fact store. The graph learns it through the SDK infrastructure extractor.
- An operator moves a role between entries by editing the file. The check operation then validates the result.
