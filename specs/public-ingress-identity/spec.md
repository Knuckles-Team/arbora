# ARBORA-INGRESS — Portable public ingress and identity cutover

Part: arbora.door.ingress — Public ingress

**Owner:** arbora. **Requirement ID:** ARBORA-INGRESS-R001 (Arbora deployment-consumer partition).

## Purpose and user stories

A contributor can expose a disposable Arbora instance at a domain they control, connect an OIDC provider they control, and verify the browser and MCP entrypoints without any organization-specific domain, realm, secret store, or cluster. An operator can change a served hostname without changing principal identity or weakening Host, origin, TLS, and engine authorization checks.

P0: A deployment operator supplies a public origin, TLS material by reference, an IdP issuer and client registration, and a Arbora profile. A reviewer can see the rendered ingress, callback, secret and verification contract before apply. P0: A user completes the login redirect and reaches an authorized Arbora API; a wrong host, origin, token, tenant, or callback fails closed. P1: A cutover can briefly redirect an old public origin to a new one after both origins and IdP callbacks are explicitly authorized; the redirect expires and does not broaden the API Host allowlist.

## Functional requirements and acceptance

| ID | Requirement | Observable success |
|---|---|---|
| IN-01 | A deployment profile declares one canonical HTTPS origin, exact allowed host, TLS certificate reference, service target, identity provider issuer, client ID, callback URI and client-secret reference. No value is inferred from a local machine or organization convention. | A dry run renders these fields and refuses missing or malformed inputs with section/key diagnostics. |
| IN-02 | The Arbora serving process and ingress agree on forwarded scheme/host, trusted proxy boundary, Host allowlist, secure cookie origin, callback URL, and WebUI base URL. Proxy headers from an untrusted peer are ignored. | A valid HTTPS request reaches the same Arbora gateway identity middleware as direct requests; spoofed headers do not change authority. |
| IN-03 | A non-loopback listener requires TLS at the public boundary, validated JWT/JWKS identity, exact Host admission, same-origin cookie mutation, and tenant-scoped authorization. No anonymous fallback or unsigned engine call is introduced. | Authenticated tenant request succeeds; missing/invalid token, wildcard Host, wrong Origin, and cross-tenant request fail before effects. |
| IN-04 | A host cutover requires explicit old and new origins, time-bounded redirect policy, both IdP callback registrations, certificate coverage, and a rollback plan. Redirect only safe browser navigation; never redirect credentials or API mutation requests. | Browser navigation reaches the new origin; old API POST and out-of-window redirect fail without leaking credentials. |
| IN-05 | An independent contributor can use a local OIDC fixture and loopback TLS/ingress fixture for required PR checks. A real provider and DNS certificate are optional release acceptance evidence. | CI runs deterministic positive and negative contract tests without a private cluster, domain or secret store. |
| IN-06 | The deployment doctor and post-apply probe report a redacted profile digest, ingress reachability, TLS hostname match, IdP discovery/callback agreement, authenticated MCP `tools/list`, and a denied request. | One exact-revision receipt distinguishes source checks, rendered checks and served checks; secrets and raw tokens are absent. |

## User Scenarios & Testing

### User Story 1 - Expose an instance at my own domain (Priority: P1)

A deployment operator supplies a public origin, TLS material by reference, an IdP issuer and a client registration, then reviews the rendered contract before apply.

**Acceptance Scenarios**:

1. **Given** a complete generic profile, **When** the operator renders it, **Then** the output shows the origin, callback, secret references and a profile digest, and no secret value.
2. **Given** a profile with a missing TLS reference or an HTTP non-loopback origin, **When** the operator loads it, **Then** the load refuses and names the key at fault.

### User Story 2 - Sign in through the public origin (Priority: P1)

A user completes the login redirect and reaches an authorized Arbora API.

**Acceptance Scenarios**:

1. **Given** a valid token, exact Host and same-origin request, **When** the user calls the API, **Then** the engine sees the verified principal and tenant scope.
2. **Given** a wrong Host, origin, token, tenant or callback, **When** the request arrives, **Then** it fails closed before any effect.

### User Story 3 - Move to a new hostname (Priority: P2)

A cutover redirects the old public origin to the new one for a bounded window.

**Acceptance Scenarios**:

1. **Given** both origins and both IdP callbacks are authorized, **When** a browser navigates to the old origin inside the window, **Then** it reaches the new origin.
2. **Given** an old-origin API POST or an expired window, **When** the request arrives, **Then** no redirect happens and no credential leaks.

### Edge Cases

- Forged forwarded host or scheme from an untrusted peer: the transport Host stays authoritative or the request is rejected.
- A redirect window longer than 90 days: the render refuses with `LEGACY_REDIRECT_TOO_LONG`.
- A dry run never reads a credential.

## Requirements

- **FR-001**: A profile declares one canonical HTTPS origin, TLS reference, callback and trusted proxy, and refuses any missing or malformed key. Rows: `ARBORA-INGRESS-R001.1`.
- **FR-002**: The environment render emits the origin, callback and proxy values that the browser boundary and the OIDC callbacks read. Rows: `ARBORA-INGRESS-R001.2`.
- **FR-003**: A legacy hostname redirects only safe navigation and only until its expiry date. Rows: `ARBORA-INGRESS-R001.3`.
- **FR-004**: A served probe proves sign-in and both endpoints under the new hostname. Rows: `ARBORA-INGRESS-R001.4`.

## Success Criteria

- **SC-001**: Every defect in the T-IN-02 fixture set is refused with a key-naming diagnostic and no secret value. Rows: `ARBORA-INGRESS-R001.1`.
- **SC-002**: The rendered output of a complete profile contains the exact origin, callback and proxy values. Rows: `ARBORA-INGRESS-R001.2`.
- **SC-003**: A render with a redirect date beyond 90 days refuses. Rows: `ARBORA-INGRESS-R001.3`.
- **SC-004**: The probe exits 0 after sign-in and both endpoint answers under the new origin. Rows: `ARBORA-INGRESS-R001.4`.

## Assumptions

- The operator supplies the TLS ingress, DNS and OIDC provider; this spec validates and renders their inputs only.
- Secrets arrive as references and never as values.

## Architecture, interface, and boundaries

Arbora owns the deployment profile validation, rendered application settings, gateway identity admission, and health/functional observations. The infrastructure operator supplies a standards-compliant TLS ingress and DNS; the IdP supplies OIDC discovery, signing keys and callback registration. [Access control](../identity-access/spec.md) owns login/session/issuer policy. [Portable deployment](../portable-deployment/spec.md) owns the common profile and installer. The browser owns only rendering and calls the Arbora public API. The graph engine remains the durable authorization authority.

Profile inputs are generic: `public_origin=https://graph.example.test`, `ingress_host=graph.example.test`, `tls_certificate_ref`, `idp_issuer`, `oidc_client_id`, `oidc_client_secret_ref`, `callback_uri=https://graph.example.test/auth/callback`, `trusted_proxy_cidrs` or a named proxy identity, and `legacy_redirect` with explicit expiry if used. These names define required semantics; `plan.md` determines how they map onto the existing closed profile schema. Secret values never enter a profile, resource annotation, log, or receipt.

Out of scope: provisioning a specific DNS provider, certificate authority, OIDC tenant, or secret backend. Building another identity issuer. Universal access to private services. The implementation must reuse `arbora.deployment.genesis_environments`, `config_generator`, `doctor`, and `arbora.gateway.graph_api` rather than introducing a parallel admission service.

## Success criteria and traceability

| Requirement | Requirement ID | Design | Tests | Acceptance evidence |
|---|---|---|---|---|
| IN-01 | ARBORA-INGRESS-R001 | [Profile contract](plan.md#profile-and-interface-contract) | T-IN-01, T-IN-02 | exact commit, rendered fixture |
| IN-02 | ARBORA-INGRESS-R001 | [Request path](plan.md#request-and-deployment-path) | T-IN-03, T-IN-04 | integration trace |
| IN-03 | ARBORA-INGRESS-R001 | [Security](plan.md#security-and-failure-handling) | T-IN-05, T-IN-06 | denied-request receipts |
| IN-04 | ARBORA-INGRESS-R001 | [Cutover](plan.md#cutover-and-rollback) | T-IN-07, T-IN-08 | time-boxed served probe |
| IN-05 | ARBORA-INGRESS-R001 | [Portable proof](plan.md#quality-and-release-gates) | T-IN-09 | public CI link |
| IN-06 | ARBORA-INGRESS-R001 | [Observability](plan.md#security-and-failure-handling) | T-IN-10 | redacted served receipt |

This spec represents only the Arbora consumer contract of ARBORA-INGRESS-R001. Infrastructure manifests and provider registrations have their own owners and must satisfy this contract before a hosted cutover can be accepted.

Requirement IDs are defined in [requirements.md](requirements.md); delivery state per ID is in `status.json`.
