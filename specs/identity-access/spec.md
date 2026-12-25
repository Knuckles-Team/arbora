# ARBORA-IDENTITY — ACCESS — identity, authorization, and access operations

Part: arbora.door — Door: Identity and Admission

## Evidence requirements

An implementation branch does not prove default-branch delivery or completed acceptance.
Record exact commits, jobs, and remaining gaps in `evidence.md`.
Spec publication itself earns no delivery credit.

## Outcome and scope

An operator can begin on a loopback demo, claim a durable local administrator, add external identity providers, manage users and service credentials, and request access through one Arbora API. Browser, REST, MCP, A2A, and CLI callers enter the same principal, scope, RBAC, and engine authorization path. A remote contributor can build and test the feature with local fixtures and mock providers, without an existing private deployment.

Arbora owns authentication ceremonies, local issuer, session and API composition, identity/access REST and MCP operations, serving policy, CLI, and diagnostics. The engine owns durable identity records, RBAC, grant/lease decisions, transactionality, and audit authority. Agent orchestration consumes a verified principal and cannot grant its own scopes. The browser app displays and invokes Arbora APIs; it does not infer roles. No second Arbora user database is permitted.

## User stories and acceptance

### User Story 1 - Bootstrap safely (Priority: P1)

A fresh tiny install works in full as one local person, without an account or a provider. It listens on loopback. A network address needs an express setting. A request with a foreign Host or Origin is refused.

### User Story 2 - Move between modes without losing ownership (Priority: P1)

An administrator can claim, link, and transition among `none`, `local`, and `external`. Principal IDs, owned objects, roles, and grants survive a reversible round trip. Every transition rotates credentials and revokes prior browser sessions as specified below.

### User Story 3 - Administer identities and access (Priority: P1)

A fresh-MFA console administrator can manage users, sessions, keys, roles, groups, providers, and policies. Review audit events. Request/approve/deny/revoke elevation. And explain effective access. A delegated agent, stale MFA session, or service token cannot perform a console-only mutation.

### User Story 4 - Use local or external login (Priority: P2)

Local password, TOTP, WebAuthn, recovery code, OIDC, LDAP, SCIM, and SAML flows produce the same stable principal and narrowed effective scopes. A revoked session, key, or group membership loses access on the next relevant check.

### User Story 5 - Develop in isolation (Priority: P1)

A contributor runs contract tests with a local engine fixture and mock IdP/LDAP/SMTP adapters. No public PR gate needs a pre-existing host service, private realm, inventory, or secret.

### Acceptance scenarios

1. **Given** a fresh install on a loopback bind in `none` mode, **When** a client calls the served MCP or HTTP surface, **Then** the request acts as the local person with all rights and the notice about the mode is shown.
2. **Given** a network address without the express setting, **When** the host starts in `none` mode, **Then** the start is refused and names the setting.
3. **Given** an administrator who claimed the local administrator account, **When** a mode transition completes, **Then** principal IDs, owned objects, roles and grants are unchanged and prior browser sessions are revoked.
4. **Given** a console administrator whose MFA is older than the configured age, **When** the administrator calls a mutating `identity.*` operation, **Then** the call refuses with `MFA_STALE` and nothing is written.
5. **Given** a revoked session, key or group membership, **When** the next request arrives, **Then** access is denied at that check.
6. **Given** a contributor with only a local engine fixture and mock IdP, LDAP and SMTP adapters, **When** the portable test suite runs, **Then** every gate passes without a host service, private realm or secret.

## Edge Cases

- A wrong username and a wrong password return the same 401 body, and a throttled login returns that body too.
- A cookie that is malformed, ambiguous, revoked or expired refuses; it never falls back to the bootstrap principal.
- A served scope whose name is registered with a different class refuses onboarding of that server.
- A directory sync plan that would deprovision more than the configured fraction of users refuses and keeps the prior state.
- A SAML assertion that is unsigned, wrongly signed, signature-wrapped, expired, replayed or addressed to another audience refuses.
- A SCIM token scoped to another provider is refused; deactivation never deletes owned data.
- A delegated agent, a stale-MFA session or a service token cannot perform a console-only mutation.
- A bearer without a signed tenant claim is refused before any handler runs.

## Assumptions

- The engine owns durable identity records, RBAC, grant and lease decisions and audit; Arbora holds ceremonies, the local issuer, serving policy, the CLI and diagnostics.
- The signing key is held as a secret reference and never as inline material.
- SMTP is optional; without it the administrator-issued reset and recovery-code paths remain.
- Rows marked planned in `test-spec.md` have no running test yet; their callers and shapes name where the code will be wired.

## Functional requirements

| ID | Requirement and independently observable result | Source IDs |
|---|---|---|
| IA-01 | Read durable `auth.mode ∈ {none,local,external}` from the engine singleton. Use configuration only to seed first boot. Mode transitions use an epoch compare-and-swap and typed conflict. | ARBORA-IDENTITY-R003, ARBORA-IDENTITY-R004, ARBORA-IDENTITY-R013 |
| IA-02 | Resolve one opaque, stable principal ID before minting a short-lived RS256 local-issuer token. `sub` equals that ID. Publish discovery and JWKS; store the signing key through a secret reference; rotate with bounded overlap. Never forward an upstream human token as the engine principal token. | ARBORA-IDENTITY-R003 |
| IA-03 | In `none`, serve every function to one local person with all scopes. A write needs only its confirmation. The person is known by a local secret or the page session, never by the address alone. Listen on loopback, and on a network address only with an express setting. Refuse a foreign Host or Origin, and show the mode in session, status, MCP initialize and doctor. | ARBORA-IDENTITY-R004 |
| IA-04 | Implement local registration policy, login/logout, password change and reset, opaque server-side session, CSRF token, session fixation rotation, throttling and uniform public errors. Session revocation takes effect by the next request. | ARBORA-IDENTITY-R005 |
| IA-05 | Support TOTP with replay guard, WebAuthn with origin/RP binding and signature counter policy, one-use recovery codes, and group-configured MFA enrollment. Enrollment is optional by default; privileged console actions still require fresh MFA. | ARBORA-IDENTITY-R006 |
| IA-06 | Expose identity operations for self, users, sessions, keys, service accounts, roles, groups, providers, mapping dry-run, policy, mode, issuer and audit. Mutations require exact `identity:admin`, operator-console origin and fresh MFA. `identity:provision` is a separate SCIM-only scope. | ARBORA-IDENTITY-R007, ARBORA-IDENTITY-R018 |
| IA-07 | Replace static MCP tokens with expiring service-account/API keys. At every use, effective key scopes are intersected with current owner scopes; revoked/expired keys fail immediately. Keys cannot carry approver scopes. | ARBORA-IDENTITY-R008, ARBORA-IDENTITY-R023 |
| IA-08 | Support multiple OIDC providers with PKCE, state, nonce, verified issuer/audience, deterministic ordered mapping, JIT policy, explicit link-claim, and upstream logout hint. Verified-email linking defaults off. Removing an upstream group removes its sourced role at next login/sync. | ARBORA-IDENTITY-R009 |
| IA-09 | LDAP binds use TLS, escaped filters and bounded group sync including nested AD groups; disabled accounts deprovision. SCIM `/scim/v2` uses a provider-bound service account; `active=false` revokes credentials but preserves owned data. SAML is handled by the native service provider; brokering through an OIDC provider stays available. | ARBORA-IDENTITY-R010, ARBORA-IDENTITY-R011, ARBORA-IDENTITY-R012 |
| IA-10 | `arbora identity` CLI supports claim, link-claim, transition, reset-admin and rotate. Doctor reports exposed `none`, automatic service secrets, missing TLS and unavailable optional adapters with actionable codes. | ARBORA-IDENTITY-R013, ARBORA-IDENTITY-R015 |
| IA-11 | Run a shared decision table `(principal,scope,action,resource) → (allow/deny,reason)` in all three modes. Same principal and grants produce identical claims digest and engine RBAC outcome, including after a full mode round trip. | ARBORA-IDENTITY-R014 |
| IA-12 | Expose access request/list/approve/deny/revoke, approval list/grant/deny, lease and `check`/`explain_policy` operations through one service backed by engine authority. No Arbora-only approval or lease record. | ARBORA-IDENTITY-R001, ARBORA-IDENTITY-R019 |
| IA-13 | Register domain scopes by exact name and class, including `finance:read`, `fleet:read/control`, `loops:read/control`, `ops:read/admin`; consume the generated engine scope registry. `kg:admin`, `admin` and local stdio do not imply fleet or MCP scopes. Unknown tools and missing authority fail closed. | ARBORA-IDENTITY-R002, ARBORA-IDENTITY-R020, ARBORA-IDENTITY-R022 |
| IA-14 | Depend on identity ports/DTOs from serving composition; inject implementations into MCP, gateway and web host. No circular import or second issuer/session implementation is allowed. | ARBORA-IDENTITY-R021 |
| IA-15 | Optional SMTP sends reset, verification and invite messages through a configured adapter. If absent, hide email-only affordances and retain admin-reset/recovery-code paths. | ARBORA-IDENTITY-R016 |
| IA-16 | Every Arbora engine client, including bootstrap, REST, MCP, A2A, CLI and background service calls, supplies a verified local-issuer or permitted service token before the engine removes its authentication opt-out. A missing, invalid or denied token must never trigger an unsigned retry or compatibility fallback. | ARBORA-IDENTITY-R017 |
| IA-17 | The operation API publishes RFC 9728 protected-resource metadata and points its `401` challenge at it, so a client discovers the issuer from the door. | ARBORA-IDENTITY-R030.3.1 |

## Cross-repository contract, fully stated here

The engine accepts an authenticated request with tenant, audience, `sub`, `scope` and role claims; it verifies issuer/JWKS and computes RBAC, CheckAccess, elevation, lease, identity writes and audit atomically. Arbora must treat a missing method, stale capability registry, or unavailable engine as `UNAVAILABLE` or a typed denial and must not locally approve. Arbora must prove signed token carriage on every client path before the engine removes its authentication opt-out; afterward, the engine refuses unsigned envelopes. The engine's typed identity methods return redacted records and decision reason codes; password/hash/secret columns never cross the API. Scope class rules are: `user` and `domain` may be assigned to humans; `service-only` may only reach service accounts; `approver` only reaches direct human members of designated approver groups and never API keys; `admin` reaches humans subject to configured group MFA rules. A role change replaces the complete engine RBAC role projection in the same transaction.

The agent layer receives the verified principal, narrowed scopes, tenant and delegation chain, and must not mint a stronger identity. The browser UI uses `/auth/session` and the REST operation results as its only authority. These statements are part of this spec and remain actionable if another repository's spec is unavailable.

## Non-goals and unresolved decisions

Arbora does not store durable identity tables, evaluate final graph RBAC, own source-specific connector credentials, or rewrite object owners during authentication changes. SAML sign-in is native: Arbora is the service provider and validates assertions itself; an OIDC broker is an optional alternative. A concrete SMTP service is optional. Existing row labels are historical intake labels, not current verification.

## Completion rule

Completion requires an exact default-branch commit containing all Arbora behavior in scope. The contract, negative security, browser/MCP/CLI, three-mode oracle, quality, and release tests must pass on that commit. Record the evidence required by `test-spec.md`. A partial implementation must retain an explicit gap and cannot advertise its operation as complete.

Requirement IDs are defined in [requirements.md](requirements.md); delivery state per ID is in `status.json`.

## Strict local producer contract

The local producer consumes the existing EG identity operation's authoritative
`kind=resolution` reply. Its value must include `request_context` with explicit
`principal`, `tenant`, `audience`, `agent_id`, `roles`, `scopes`, `policy_version`
and `delegation`. A raw principal lookup is not credential authentication.
Missing fields, unknown kinds, coercions, duplicate entries and disagreement
between the resolution and context refuse issuance. Roles and scopes remain
separate exact sets. The producer accepts direct identity only while delegated
grant authority is unavailable; explicit `agent_id == principal` and an empty
chain must originate in the qualified credential-resolution result.

Local claims use stable `sub`, `tenant_id`, `principal_kind` (`human` or
`service`), exact `scope`, separate `roles`, and the supplied policy, agent and
delegation fields. Grant narrowing intersects both the signed scope and the
context scopes. Token expiry is the minimum of the configured lifetime (at most
300 seconds) and the verified source credential/session expiry. Missing source
expiry cannot be defaulted. The JWT remains outer `oidc_token`, never a field
inside the strict engine request context. A parsed DTO or prepared claim mapping
alone establishes neither authentication nor current engine authority.

Browser credentials use only `__Host-arbora_session`, an opaque 256-bit secret
with server-side hashed storage. Cookie attributes are Secure, HttpOnly,
SameSite=Lax and Path=/, without Domain; lifetime is bounded by authoritative
idle/absolute expiry. A malformed, ambiguous, revoked or expired presented
cookie refuses, never falls back to bootstrap. Absent credentials may use only
an explicitly qualified none-mode path. Cookie mutations require configured
exact trusted Origin and session-bound CSRF on the actual request.

The browser producer implements the existing WebUI
`BrowserSessionAuthority.verify_request(scope) -> BrowserSessionEvidence` port;
it does not define another evidence DTO. Its private binding must preserve the
exact scope object, immutable method/path/query/origin/credential snapshot,
forwarded JWT and exact caller-session instance. Recheck after awaits and before
invocation; release request-local bindings on completion, refusal, cancellation
and refresh. Request state and headers cannot install authority. A routing
marker is a hint only. Cross-process raw-header proof is unsupported.

EG must supply an opaque session binding reference (not the short SessionView
display handle), effective expiry after authorized touch, explicit pending state
and nullable authoritative MFA timestamp. Console mutations require direct human
identity, exact `identity:admin`, console origin and completed MFA aged no more
than 900 seconds. Other operations retain their own policy. The existing
`identity:authenticate` ServiceOnly scope permits consuming an already
provisioned verified broker, never self-minting or provisioning its grant.


## Scoped credential and protocol authority

R023.1 through R023.6 require an explicit grant of the engine before a call uses the connected account of another person.
R017.3 through R017.8 require stateless bearer validation with a signed tenant claim and independent current EG authorization.
R019.1 through R019.6 require exact default-deny resource grants at web, SSH, RDP and database protocol boundaries.
Existing OIDC mapping remains under R009. Host co-location grants no credential or resource access.
Missing broker, SDK transport and EG/protocol enforcement wiring keeps these capabilities unavailable.

## Additional owner requirements

- `ARBORA-IDENTITY-R026.8`: Owner scope and complete acceptance are defined in requirements.md.
