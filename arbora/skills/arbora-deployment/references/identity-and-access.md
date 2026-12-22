# Identity and access

## Today: external OIDC only

arbora authenticates with an external OIDC issuer only (`AUTH_TYPE=jwt`,
`AUTH_JWT_ISSUER`, `AUTH_JWT_JWKS_URI`, `AUTH_JWT_AUDIENCE`) and refuses any
non-loopback bind without a token verifier.

- Two OIDC clients: the browser client (auth code + PKCE; the human's identity)
  and the web UI backend's service client (client credentials). A role granted
  to one never flows to the other — always name which one you grant.
- People: `kg:read`/`kg:write`/`kg:admin` for graph access, plus `webui:admin`
  for UI admin surfaces.
- The web UI backend service client: `kg:write` (or `kg:read` for read-only)
  **and** `admin:cluster-read` — every placement resolution needs it and fails
  closed with `ACCESS_DENIED: ... lacks required scope 'admin:cluster-read'`
  without it. Grant only scopes the session allowlist accepts; a role outside it
  is silently dropped.
- The identity broker: a third client (client credentials) that holds exactly
  `identity:authenticate`. `IDENTITY_BROKER_CLIENT_ID` names it and
  `IDENTITY_BROKER_CLIENT_SECRET_REF` its secret (`env://` or `openbao://`).
  Arbora fetches and renews the token at the endpoint of the process identity
  or of `AUTH_JWT_ISSUER`; set `IDENTITY_BROKER_TOKEN_URL` for another one.
- `AUTH_APPROVAL_CLIENTS` names, as a JSON list, the clients through which a person
  approves, for example `["web-ui"]`. Name only a client that signs in people through a
  browser, never one of an agent, of an automation or of arbora itself; arbora refuses to
  start with its own. A decision counts only when the token of that very request was issued to a
  named client. A person may then also approve what an agent or a run asked for under
  their login. What they asked for on the same page needs a session of arbora's own
  sign-in with a second factor of the last five minutes. While the list is empty, every
  approval needs that. The same holds for changes of servers, outside agents and
  applications, tool switches, policies, the sync of secrets and elevations.
- After any role change, sign out (`/auth/logout`) and in again: a token minted
  before a grant never carries it.

## Scopes

Scope classes enforced by the identity store:

- **user** (`kg:read` < `kg:write` < `kg:admin`, hierarchical) and **domain**
  scopes (e.g. `finance:alerts`, `finance:track`) — assignable to people;
- **approver** (`rbac:approve-elevation`, `finance:approve-live-order`) — only
  through the built-in groups `elevation-approvers` / `live-order-approvers`,
  human, direct membership; never a service account or API key; with no
  members every such request is refused;
- **admin** (`kg:admin`, `webui:admin`, `identity:admin`, `identity:read`) —
  human only. `webui:admin` opens UI admin surfaces and grants nothing
  graph-side; `kg:admin` implies neither the identity scopes nor
  `graph:admin` (the exact graph-lifecycle scope for create/delete/clear graph).

Fleet access is granted separately with the exact scopes `mcp:discover` (find,
list) and `mcp:delegate` (load, call); no administrative scope implies them —
grant them deliberately to the people and clients that should reach the fleet.

A dedicated telemetry collector identity, scoped to `telemetry-write` for one
tenant, never holds graph scopes. Domain users never hold infrastructure
scopes: arbora executes on their behalf after checking the caller's domain
scope and read authority over the subject (the confused-deputy rule).

## Symptom → cause

| Symptom | Cause | Fix |
|---|---|---|
| UI loads, graph shows 0 nodes, no tools, panels 503, data provably present | the user holds only a UI role, no `kg:*` scope | grant the graph scope, sign in again |
| a granted permission has no effect | stale token minted before the grant | sign out and in |
| every approval stays pending | the approver group is empty, or the only member is the requester | add a second human deliberately (with MFA required for the group) |
| `/health/ready` shows `sign_in: unavailable` with `IDENTITY_PROVIDER_UNAVAILABLE` | the provider's token or key endpoint does not answer | restore the provider; arbora tries again by itself |
| the same with `IDENTITY_BROKER_CLIENT_REFUSED` | the provider refuses the broker's client | correct the client id or the secret; arbora reads the secret again at each try |
| the same with `IDENTITY_BROKER_REFUSED` | the broker's token has another scope, tenant or audience, or is the process principal | correct the broker's client at the provider |

## Not available yet

These capabilities are designed but not served by `main` today. Verify against
the installed release before relying on any of them.

**Identity modes.** A durable, engine-stored identity mode
(`ARBORA_AUTH_MODE`: `none`/`local`/`external`) replacing the external-OIDC
path above, with one authorization path regardless of mode:

```
authenticator (per mode) → identity store → ONE stable principal id + scopes
  → arbora local issuer mints a short-lived token (sub = principal)
  → session → engine envelope → engine scope check / RBAC → executor
```

- `none` — demo, loopback only: the authenticator always answers "the
  bootstrap administrator" (a normal administrator, not in any approver
  group). Guard rails: arbora and the web UI bind loopback only unless
  `ARBORA_AUTH_NONE_EXPOSE` is exactly
  `I-UNDERSTAND-ANYONE-WHO-CAN-REACH-THIS-PORT-IS-ADMIN`; `single-node-prod`
  and `enterprise` refuse `none` without the same acknowledgement; every
  request's Host must be `localhost`/`127.0.0.1`/`[::1]`; a red banner, a
  `[DEMO]` title and a startup warning mark the install unsecured.
- `local` — built-in users. This version cannot set up local accounts for
  people: `arbora-identity claim --username <name>`, run with a terminal on the
  host, creates one emergency administrator, and that account does not sign in
  through the web interface. Passwords follow
  NIST 800-63B; MFA (TOTP, WebAuthn, recovery codes) is optional per user and
  can be required per group.
- `external` — an identity provider for people: one or more OIDC providers,
  SAML 2.0, LDAP/AD and SCIM 2.0, with ordered claim-mapping rules and JIT
  provisioning. Break-glass: `local_fallback=break-glass` keeps local
  credentials for administrators only, so an IdP outage never locks every
  operator out.

Transitions (`arbora-identity` CLI): `none → local` (`claim`), `none/local →
external` (`link-claim` then `transition --to external`, then `add-approver` for
the first person who may approve), `external → local`
(`transition --to local`), any `→ none` (`transition --to none --ack <text>`,
needs loopback + the exact acknowledgement + an identity-admin session). Every
transition rotates the issuer signing key, revokes all sessions, and needs
operator approval; none deletes an account, credential, link, grant or owned
datum.

**Request-time Eunomia enforcement.** A policy-gate-backed MCP/API intent
surface exists in code (`arbora/api/mcp/`) but is not yet mounted into the
served surface. Once it is, `EUNOMIA_TYPE` (`none`/`embedded`/`remote`) selects
per identity mode, fails closed when on and the policy service is
unreachable, and only narrows authority — visibility stays scope-filtered even
with it off.

**arbora's own service identity** holds the roles that `docs/deployment.md`
lists. Six of them record and check approvals: `node:read`, `node:write`,
`kv:read`, `kv:write`, `identity:read` and `observe:read`. Arbora refuses to
start without one of them and names it. Never grant this identity
`identity:admin`, `identity:authenticate`, `approvals:decide` or a place in an approver group: it records
a person's decision and never makes one. The `arbora-identity` commands need no
such grant: each run makes itself a credential of at most five minutes with
only the right that its calls need (`identity:admin`; `transition` also
`identity:authenticate`, `add-approver` also `security:audit-write`), signed with the engine secret that
only a person on the host can read.

The generated admission file holds these roles as `process_identity_roles`; their source is `PROCESS_IDENTITY_ROLES` in
`arbora/deployment/config_generator.py`. The engine gives four of them to a
service and to no person: `capacity:read`, `capacity:admin`, `lease:read` and
`security:check`. arbora uses these for a person whose own right it has just
checked, inside that one operation. Without them the operation answers
`UNAVAILABLE` and names the missing role.

Related symptoms once served: nobody can sign in to a fresh instance means that
the first administrator is missing (run `arbora-identity claim`); every sign-in
answers 503 while the start log names the identity broker's missing entry: run
`arbora-identity register-broker`; startup refused for a non-loopback bind in `none` means a
missing acknowledgement; discovery empty with `POLICY_UNAVAILABLE` means
Eunomia is on and the policy service is unreachable — restore it, never turn
Eunomia off to compensate.

## Cutover acceptance

Verify this sequence against the installed release before relying on it; see
[Not available yet](#not-available-yet) above.

Use a fresh store or a backed-up existing one and record the running image
digest before changing identity mode. The mode is durable engine state:
changing `ARBORA_AUTH_MODE` after first boot is not a transition. Run the CLI
under an administrator's own authority; it prompts for the password and second
factor. `none → local` uses `arbora-identity claim --username <name>`;
`local → external` requires an enabled IdP, reviewed mapping dry-run and a
linked administrator before `arbora-identity transition --to external
--local-fallback break-glass --as <name>`. The signer rotates and sessions are
revoked. If the IdP is unavailable, nobody signs in through the browser; an
operator works on the host with the `arbora-identity` commands.

A browser probe must check the whole path. Begin at
`/auth/oidc/login?provider=<provider id>`, follow the IdP's PKCE authorization-code form and
callback, then fetch `/auth/session` with that cookie. Compare the returned
principal and **server-resolved** role for ordinary and administrator test
users. Never infer admin authority from a UI label or a service token.

Capture only statuses and synthetic principal identifiers as evidence. Never
log session cookies, bearer tokens, passwords, TOTP seeds or reset
tokens. A Keycloak discovery success, health response, and test-namespace pass
are preparatory checks; repeat the browser path on the production URL after
rollout. See the public `docs/identity.md` for the full operator sequence.
