# First-boot verification

Run every applicable step in order and record evidence (redacted). A green
health endpoint proves the process is up — nothing more. The deployment is
`verified` only when a **person can sign in through a browser** and reach the
graph, and an agent can reach the same backend over MCP.

## 1. Process and engine

- [ ] `GET /health` and `GET /health/ready` on the API port return 200 with an
      allowed Host header; readiness reports the engine reachable.
- [ ] Exactly one writer: one arbora pod/container; the engine store lock is
      held by that unit only.
- [ ] `arbora-doctor` (and `setup-config doctor --profile <profile>`)
      has no failing in-scope check. Note every WARN: `none` mode exposed,
      auto-generated engine secret, Eunomia off, default policies.
- [ ] The persist directory is the durable volume (not ephemeral storage).

## 2. Identity

- [ ] `GET /auth/session` reports the external-OIDC identity.
- [ ] sign in through each enabled IdP; sign out signs the session out of
      arbora.

## 2a. Engine identity store and agent runs

- [ ] The tenant's engine identity store is claimed once per tenant graph: an
      operator runs `arbora-identity claim --username <name>` (local mode), which
      also registers the identity broker; for a store claimed before, run
      `arbora-identity register-broker`. Until then every A2A
      message answers `DELEGATION_UNAVAILABLE` with the reason
      `IDENTITY_NOT_INITIALIZED`.
- [ ] Each identity-provider subject that may run an agent is an engine user.
      The engine assigns the user's principal id (`usr:<id>`) at the first
      federated sign-in, and the caller cannot choose it. Arbora asks the
      identity broker for it with `external_login` once per verified token, so
      a linked subject always answers the same id; it keeps the id in memory
      for the token's lifetime and never persists it.
      `external_login` is sent under the one identity broker: create a
      confidential client at the provider, distinct from the process identity,
      that holds exactly `identity:authenticate`. Name it in
      `IDENTITY_BROKER_CLIENT_ID` and its secret reference in
      `IDENTITY_BROKER_CLIENT_SECRET_REF`; arbora fetches the token and renews
      it. Arbora refuses to boot when the broker is the process principal or
      holds any other scope. When the provider does not answer, arbora boots
      and `/health/ready` reports `sign_in` as `unavailable`.
      The id is the provider's registry id (`AUTH_IDP_ID`, default
      `primary-oidc`), never the issuer: run `arbora-identity register-idp
      --issuer <issuer> --map <claim>=<value>=role:<id>` after `claim` and
      `rotate`, then `link-claim` and `transition --to external`. Until the
      store is external, `external_login` always fails.
      Never assume it equals the subject: a run's delegation names that id,
      and a subject the engine does not know (just-in-time policy Deny) is
      refused `PRINCIPAL_UNKNOWN`.
- [ ] The engine role of such a user (the `role:<id>` of `--map`) holds
      `identity:self`, `kg:read` and `kg:write`. Without them a message answers
      `DELEGATION_UNAVAILABLE` with the reason
      `IDENTITY_DELEGATION_EXCEEDS_GRANTS` and the needed scopes. For the
      agent's tools the role also holds `mcp:discover` and `mcp:delegate`; a
      run without one is not offered that tool when it is resumed. No other
      scope of the token is needed, so do not widen the role for it.
- [ ] An A2A `message/stream` by a provisioned person answers, not
      `DELEGATION_UNAVAILABLE`.
- [ ] Each automated caller that no person watches, such as a monitoring
      webhook, has one row in `standing_authorizations.json` naming its one
      operation and its exact principal. No row grants a destructive, admin or
      money operation, `fleet.call` or a wildcard: any of them stops the start.
- [ ] An approval rule for `fleet.call` exists, so a destructive connector tool
      can be approved. A rule for `fleet.call:<server>:<tool>` gates one tool.

## 2b. The first approver

An approval counts only when the engine's directory names an active person of the
group `action-approvers`. A role in the token alone is not enough, so a new
installation and an upgraded one both need this step once:

- [ ] The person signs in once, so the directory has an entry linked to the
      provider's subject.
- [ ] On the host, with a terminal, a person runs `arbora-identity add-approver
      --provider <registry id> --subject <subject>`. The command makes itself a
      credential for this one run and stores nothing. It shows provider, subject and person and waits for the subject to
      be typed. For a person who cannot sign in first, add `--person <directory
      id>` to create the link; an existing link is never moved.
- [ ] That person approves one harmless plan with a fresh second factor. Do this
      before the first real change is due.
- [ ] A further approver is added with the operation
      `identity.groups.set_members`, and the present approver approves it. Only
      when no approver can approve any more, a person runs `add-approver` on the
      host with `--even-if-one-exists`. It adds one person, removes nobody and
      resets no second factor.

After a restore of an older store, treat every plan that was approved before the
restore as open: check in the target system whether its call already ran before
you approve it again.

## 3. Browser sign-in path

Drive a real browser session (a headless browser is fine) — never only a
service token:

- [ ] open the web UI hostname, follow every redirect, complete the login form
      at the external IdP (and MFA where required);
- [ ] land on the dashboard with a session cookie;
- [ ] a graph-backed panel shows data (a non-empty graph for a seeded install,
      or a successful empty query) — not 0 nodes with 503s;
- [ ] the fleet/tools panel lists tools the user is entitled to;
- [ ] sign out, and confirm the session no longer works.

## 4. MCP and API control plane

- [ ] An MCP client completes `initialize` and `tools/list` over the API
      hostname with a real credential; the intent tools `ask`, `find`, `write`,
      `act`, `manage` and `why` are listed.
- [ ] `find(intent="<connector> tools")` returns fleet items for a caller holding
      `mcp:discover`; one read-only `act(op="fleet.call")` succeeds for a caller holding
      `mcp:delegate`; a caller without them is refused.
- [ ] The same read through the HTTP API returns the same result (surfaces
      agree).
- [ ] One read-only delegated run on the configured model calls an allow-listed
      tool and records model, tool and graph spans in one trace.

## 5. Service identities and policy

- [ ] arbora's own token carries exactly its service scopes and **neither**
      `kg:admin` **nor** an approver scope.
- [ ] Approver groups contain only the intended people; a request by their
      only member stays pending.

## 6. Secrets, persistence, telemetry

- [ ] Every secret setting resolves from its reference; no value appears in
      config, logs or traces.
- [ ] Restart the unit: the engine reopens the store, data is intact, sessions
      behave per policy.
- [ ] A backup was taken and a restore was tested in isolation.
- [ ] Traces arrive at the OTLP endpoint; `/metrics` includes engine series.

## Not available yet

Once served, also verify: a policy-filtered MCP/API intent surface (an item
the policy denies is absent from discovery and its call is refused; stopping
the policy service makes discovery fail closed with `POLICY_UNAVAILABLE`,
then restore it); the identity-mode session cookie (`__Host-arbora_session`);
a principal-scoped lease-kind allowlist for arbora (an allowed kind
succeeds, another kind is refused); browser RUM samples arriving when an
endpoint is configured.

## 7. Record

Profile, mode, image digests, chart/Compose revision, each step's evidence, open
WARNs with owners, and the rollback artifact.
