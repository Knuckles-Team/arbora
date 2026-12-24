# Test contract — ARBORA-IDENTITY-ACCESS

These integration tests have not run for this spec. No pass is inferred from prior source snapshots.

## Portable fixture

Use an ephemeral engine process or in-memory contract fixture implementing the public identity/access methods, a generated local signing key, deterministic clock, mock OIDC issuer/JWKS, mock LDAP directory, SCIM client, mock SMTP port and browser test server. The ordinary PR suite must provision its own dependencies and data; it must not depend on an operator's live identity provider, host inventory, secret backend, network address or sibling checkout. Record a missing optional live adapter as a skip in a separate deployment profile. Never skip the local contract fixture for that reason. Secrets remain fixture-only.

| Test | Requirements | Level and fixture | Positive result | Negative / boundary result |
|---|---|---|---|---|
| IT-01 | IA-01, IA-02 | Engine contract + local issuer | First boot seeds mode once. Discovery/JWKS verify a token whose `sub` is stable. CAS increments epoch. | Competing epoch conflicts. Wrong `kid`, audience, tenant and expired token fail. Configuration drift does not overwrite stored mode. |
| IT-02 | IA-03 | Served loopback HTTP/MCP | `none` serves the local person with every scope, reaches engine RBAC, displays mode and warning in session/status/MCP initialize. | Non-loopback refuses startup. DNS-rebinding Host and missing/cross-origin Origin on cookie mutation reject before token minting. Approver/live-order requests deny. |
| IT-03 | IA-04 | Browser + local account fixture | Register under policy and log in. Rotate session on login/privilege change, change password, reset once and log out. Next request sees revocation. | Unknown username and wrong password give the same public response; throttling applies. Missing/replayed CSRF, reused reset token, stale session and fixation ID fail. |
| IT-04 | IA-05 | TOTP/WebAuthn ceremony fixtures | Valid TOTP, passkey and recovery code authenticate. Configured group rule requires enrollment. Action step-up succeeds within freshness window. | Replayed TOTP step/code, wrong RP/origin/challenge, stale MFA, non-enrolled required-group member and bad sign counter fail. Optional-default user can sign in without MFA. |
| IT-05 | IA-06 | REST/MCP operation contract | Admin console can manage a user, role, session, key, provider, policy and audit. Self sees own redacted record. Dry-run names resulting roles. | Delegated or service session, absent exact `identity:admin`, stale MFA, wrong tenant and MCP admin mutation deny. Secret/hash fields never appear. |
| IT-06 | IA-07 | API-key + owner-scope fixture | A key with a subset of current owner scopes works. Refresh is in process; one session survives key rotation as specified. | Revoked/expired keys and removed owner scopes deny the next use. Approver scope, static tokens, missing backends and replayed refresh families deny. |
| IT-07 | IA-08 | Two mock OIDC issuers | PKCE, state/nonce and subject link produce stable principal. Group removal removes sourced role. `Id_token_hint` sent on logout. | Wrong issuer/audience/signature/nonce, callback replay, unverified-email auto-link, duplicate link and privileged mapping without fresh admin MFA deny. |
| IT-08 | IA-09 | Mock TLS LDAP, SCIM client, OIDC SAML broker | Escaped query returns bounded nested memberships. SCIM PATCH deprovisions and revokes session/key while preserving owned data. Brokered SAML yields verified OIDC identity. | Plain LDAP, filter injection, disabled AD account, SCIM token for another provider, malformed PATCH, SCIM restore without policy, and raw unverified SAML assertion deny. |
| IT-09 | IA-10, IA-15 | CLI/doctor and fake SMTP | Claim/link/transition/rotate produce typed result. Doctor reports exposure and optional SMTP. Configured SMTP sends a one-use reset. | Token not printed twice or logged. Absent SMTP hides email-only option. Exposed demo and automatic service secret cause diagnostic failure. |
| IT-10 | IA-11 | Shared YAML decision table on `none`, `local`, `external` with mock OIDC + LDAP | For each `(principal,scope,action,resource)`, effective claims digest, allow/deny and reason code match. `none→local→external→local→none→local` leaves principals, owners and grants unchanged. | Deliberate role/scope divergence fails oracle; stale mode token fails after transition; concurrent flip conflicts. |
| IT-11 | IA-12 | Engine access contract + REST/MCP | Each operation returns the engine decision and audit receipt. Cover request/approve/deny/revoke, approval list, lease, check and explain. Route and MCP twin agree. | Self approval, delegated approval, expired lease, unavailable engine, missing exact scope and graph-only privilege shortcut deny. No local fallback receipt. |
| IT-12 | IA-13 | Registry and dispatch property tests | Every advertised operation has an exact registered scope/class. Domain registry export matches engine source. Fleet operation passes with exact fleet grant. | `admin`, `kg:admin`, stdio transport, unknown tool and omitted registry entry never grant fleet/MCP access. |
| IT-13 | IA-14 | Import graph + composition test | One server/issuer/session implementation is constructed and injected through ports. REST/MCP/web host share it. | Import cycle, orphan implementation, duplicate authority or direct web-host import of MCP implementation fails. |
| IT-14 | IA-16 | Served engine verifier plus each Arbora client entry point | Bootstrap, REST, MCP, A2A, CLI and background service requests carry an accepted signed local-issuer or permitted service token. Check expected allow and deny decisions. | Missing/expired/wrong-audience tokens and explicit engine denial produce a typed error. The client never retries unsigned or uses fallback credentials or auth-opt-out branches. An old client fails closed after engine opt-out removal. |

## Acceptance evidence and release checks

For each test, `evidence.md` must link a reproducible job or command with exact commit, fixture revision, result and any justified skip. The public PR gate runs the full portable suite on a clean checkout. A separate served deployment qualification may exercise a real provider; it cannot substitute for portable contract and negative tests. Browser tests must prove rendered warnings, login/MFA, key revocation and admin restriction; API-only tests are insufficient for the browser story.

Run repository checks from a clean checkout with `uv sync --extra test`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy arbora`, `uvx --from pre-commit==4.6.0 pre-commit run --all-files`, and the release workflow's build/lock checks. The scanner workflow provisions pinned CCCC, KISS, Dupehound and jscpd. Use the repository's configured thresholds and differential baseline; do not change them to fit this implementation. The current hook configuration names `complexity-staged`, `kiss-staged`, `dupehound-changed`, `complexity-census`, `kiss-census`, `jscpd-differential`, `jscpd-census`, and `scanner-versions`; the release workflow pins tool versions. Apply KISS with ports and one composition root, preserve the orphan-module gate, and reject duplicate issuer, policy and RBAC implementations. Record unavailable tool/threshold as a gap, never as a pass.

No pass on an unrelated branch, unmerged patch or earlier commit qualifies the exact landed commit. Acceptance requires IT-01 through IT-14, scanner/quality/release jobs, portable fresh-checkout proof, and resolved design decisions. A row can remain partial even if this umbrella spec is otherwise accepted.

## Strict producer regression slice

Focused source tests cover malformed/missing authority fields, immutable copied
resolution/context sets, direct-only delegation, exact scope narrowing and
source-expiry-bounded local claim preparation. Browser tests cover duplicate or
invalid cookies, exact configured Origin, mutation CSRF, cookie lifetime and
private credential digests. They cover request/session-instance substitution, including
mutation across an await. Source fixtures do not qualify the EG producer, local
signing keys, session persistence, installed generated bindings or mounted
HTTP/MCP/WebUI serving. Those acceptance requirements remain outstanding.

Additional source tests verify RS256 signatures using ephemeral in-memory test
keys read through the injected existing key-store port. They check refusal without key
provisioning and current-authority changes during issuance. Request-lifecycle
fixtures exercise the actual WebUI evidence/export class with synthetic backend
and token-verifier owners: same caller-instance resolution, after-await request
mutation, rotation/revocation, refresh invalidation, cancellation cleanup and
concurrent same-subject isolation. These establish the composed source behavior
only; no real EG/session/key-store binding or mounted deployment is qualified.

Deterministic await regressions revoke, rotate, expire or alter caller authority
during token verification in both initial binding and pre-invocation checks.
All must refuse with no invocation or retained binding. A separate case changes
caller policy during the final session resolution and requires refusal before
evidence return. These preserve the earlier cookie and effective-route probes.
| ARBORA-IDENTITY-R026.1 | `tests/identity/test_client_session.py` | Client session record. |
| ARBORA-IDENTITY-R026.2 | `tests/identity/test_client_session_open.py` | Record at session open. |
| ARBORA-IDENTITY-R026.9 | `tests/skills/test_first_boot_identity_claim.py`, `tests/a2a/test_engine_principal.py`, `tests/identity/test_identity_broker.py` | First-boot identity claim, standing grants and the engine principal of a run. |
| ARBORA-IDENTITY-R026.10 | `tests/identity/test_broker_token.py`, `tests/deployment/test_helm_identity_broker.py` | The broker token is fetched, shared, renewed and refused; the chart names its client. |
| ARBORA-IDENTITY-R026.3 | `tests/identity/test_run_attribution.py` | Runs carry the session id. |
| ARBORA-IDENTITY-R026.4 | `tests/identity/test_run_audit.py` | Audit event per run. |
| ARBORA-IDENTITY-R026.5 | `tests/identity/test_list_clients.py` | Caller-scoped client listing. | (planned: the named files do not exist yet)
| ARBORA-IDENTITY-R026.6 | `tests/identity/test_principal_parity.py` | User and service account parity. |
| ARBORA-IDENTITY-R026.7 | `tests/identity/test_cross_client_denial.py` | Cross-client denial is uniform. |
| ARBORA-IDENTITY-R027 | `tests/mcp_server/test_process_authority_renewal.py` | Process authority renews over twelve hours of 300-second tokens; failures report a reason. |
| ARBORA-IDENTITY-R029.1 | `tests/mcp_server/test_caller_run_authority.py` | A run spanning more than 3x TTL stays authorized under a fake clock. |
| ARBORA-IDENTITY-R029.2 | `tests/mcp_server/test_caller_run_authority.py` | Revocation, cancellation and the maximum lifetime stop renewal. |
| ARBORA-IDENTITY-R029.3 | `tests/mcp_server/test_caller_run_authority.py` | Fan-out children inherit the parent's renewal; audit carries no token. |
| ARBORA-IDENTITY-R029.4 | `tests/security/test_session_reference_claim.py` | Session-backed bearers carry the reference claim without token text. |
| ARBORA-IDENTITY-R029.4 | `tests/mcp_server/test_caller_run_authority.py` | The run lease opened at run start carries the caller's session reference. |
| ARBORA-IDENTITY-R029.5 | `tests/api/test_session_revocation_routes.py` | Logout and revocation routes call `revoke_caller` and audit. | (planned: the named files do not exist yet)
| ARBORA-IDENTITY-R029.6 | `tests/mcp_server/test_caller_run_authority.py` | An engine-revoked session stops renewal; engine failure never renews. |

## Served credential and resource authority acceptance

Bind R023.1 through R023.6 in `tests/identity/test_scoped_credential_reuse.py.`
Bind R017.3 through R017.8 in `tests/identity/test_bearer_tenant_ingress.py.`
Bind R019.1 through R019.6 in `tests/identity/test_resource_protocol_access.py.`

1. Start actual Arbora REST/MCP ingress, a controlled local OIDC provider, real PKCE callback and approved synthetic vault authority.
   Use real signed tokens and HTTP exchanges. Decoded claims or direct broker-helper calls alone cannot prove acceptance.
2. Serve a credential-missing operation, complete the browser ceremony, verify S256/state/nonce and read back the vault receipt.
   Resume the unchanged operation once after fresh authorization. Retry and restart without duplicating the governed effect.
3. Grant reuse to a second client for the same tenant, exact provider/resource/audience and scopes.
   Its served operation succeeds through transport injection; an unrelated co-located client fails without receiving or using credentials.
4. Inject browser opening failure, unavailable callback, absent interactive channel, input timeout, cancellation and provider exchange failure.
   Assert bounded typed outcomes, invalidated challenges and zero resumed effects. Test cross-client state, replay and failed vault persistence.
5. Clear browser-session storage and call REST/MCP with a valid bearer; identity admission must still succeed with current EG authority.
   Missing tenant, wrong audience, expiry, future not-before, invalid signature and duplicate headers refuse before handler invocation.
   A cookie cannot rescue an invalid bearer. Revocation and unavailable policy authority remain refusals after restart.
6. Enter actual web, SSH, RDP and database protocol adapters against controlled local endpoints with connection counters.
   Prove one exact user grant and one verified role grant, then deny a sibling resource and an unrelated principal.
   Wrong tenant, expired grant, unknown resource, unsupported enforcement and unavailable EG authority cause zero upstream connections.
   Revoke an active grant and observe channel termination within the specified bound; no subsequent operation reaches the endpoint.
7. Inspect served responses, traces and logs: no code, verifier, token, cookie, pasted redirect response or secret value appears.
   Receipts must join caller/client/tenant, operation, grant and vault references without claiming runtime delivery from a planned test.

The four protocol fixtures must each use their real adapter boundary; a shared permission-helper test proves none of them alone.
Absent adapters or qualified EG producer fields remain explicit acceptance blockers. These integration tests have not run for this specification change.

### Served connector and token-profile acceptance

Extend the existing named served credential/PKCE tests through actual REST/MCP ingress, connector dispatch and controlled provider exchanges.
Grant connector A and prove its authorized call succeeds. Keep tenant, principal/client, provider, audience and scopes unchanged, then target connector B.
Caller-forged connector A metadata on B refuses before secret resolution or exchange.
A genuine B identity with only A's grant also refuses before those steps.
An explicit B grant permits B without changing A's authority. Assert challenge, vault receipt and transport evidence contain the admitted connector.
Use an OIDC provider returning a signed ID token plus opaque access and refresh tokens; the declared mixed profile must succeed.
Separately prove the JWT access-token profile succeeds with valid signatures, audiences, expiry and resource bindings.
Bad JWT signature, nonce, audience, issuer or expiry refuses; a JWT failure must never retry under an opaque profile.
For exchange-bound opaque tokens, validate authenticated provider/client/PKCE and required resource/account/consent evidence without manufacturing JWT claims.
For introspection-required opaque tokens, active and correctly bound evidence succeeds; inactive, unavailable or missing required fields refuses.
An opaque token without provider expiry may use only the explicit bounded host lease. Assert evidence distinguishes the two validity sources.
Forged profile selection, wrong connector, cross-tenant binding, excess scopes and unapproved resource audience all refuse with zero resumed effects.
The outbound opaque profile must not admit an unsigned Arbora API bearer or remove its required tenant claim.
Inspect responses and logs for token/code leakage. These acceptance cases have not run. They require the runtime wiring.

## Additional owner requirements

- `ARBORA-IDENTITY-R026.8`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.

## Atomic session record consumer

ARBORA-IDENTITY-R005.1 tests exercise existing generated transport selection,
strict principal/tenant correlation, minimum expiry, missing legacy metadata,
unknown fields, incomplete MFA, bootstrap and fresh refusal after a prior
success. These fixtures prove consumer behavior only. EG native persistence,
committed response publication and real admitted host startup must be tested
against the qualified producer before claiming served acceptance.

The existing HostStartAdmission accepts the consumer session port directly.
Controlled owner fixtures check fresh session revocation and reference changes
before admission returns. They do not qualify create_agent_server or native
startup. Generated new-metadata decoding remains producer-dependent.

## ARBORA-IDENTITY-R028 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Model | `ARBORA-IDENTITY-R028.1` | A unit test round-trips the model and reads the actor flag from a fixture manifest. |
| Behavior | `ARBORA-IDENTITY-R028.2` | Tests cover one exchanged call, one process-credential call and one expired caller token. |
| Wiring | `ARBORA-IDENTITY-R028.3` | A served test calls an actor-required tool of a fixture connector and observes the bound subject. |
| Refusal | `ARBORA-IDENTITY-R028.4` | A served test asserts each code and zero child calls. |
| Evidence | `ARBORA-IDENTITY-R028.5` | A test reads the audit event and asserts the fields and no token. |
| Hot-path proof | `ARBORA-IDENTITY-R028.6` | `tests/fleet/test_delegated_identity_served.py::test_actor_required_tools_succeed_for_a_user` passes. |

Hot-path proof for `ARBORA-IDENTITY-R028`: `tests/fleet/test_delegated_identity_served.py::test_actor_required_tools_succeed_for_a_user`.

## WebUI mode and host-admission composition

ARBORA-IDENTITY-R004.7 and ARBORA-IDENTITY-R004.4: source checks live in
`tests/webui_host/test_session_boundary.py`. They cover protected defaults,
invalid/missing composition refusal, exact auth namespace routing and no
forwarding on synthetic revocation/unavailability. Required acceptance also
includes real installed startup, EG session revocation/rotation, caller binding
cleanup/cancellation, full browser login/logout/renewal, and WebSocket identity.
No source fixture or no-op factory callback satisfies those remaining checks.

### ARBORA-IDENTITY-R004.5: same-owner dispatch source tests

`tests/api/test_browser_invocation_fence.py` uses the real browser authority owner with synthetic session facts. It proves bounded HTTP dispatch, body-await revocation/scope narrowing/session rotation/expiry/MFA removal refusal, private caller/task identity, duplicate-use refusal, cancellation cleanup, registry visibility race refusal, and preservation of post-invocation failure semantics. Browser checkout returns unavailable rather than leaking authority across a streaming task. These tests do not establish a live issuer, installed WebUI composition or native effect-boundary qualification.

### ARBORA-IDENTITY-R004.6: a write needs only its confirmation

Test each kind of write with a preview and one confirmation: a file, a setting, a deletion, an approval and a write of a connector. Prove that the parameters, the target and the digest of the preview are bound and that a second use runs nothing. Prove that a tool call can not decide an approval of a run and can not change trust or rights. An agent run can not confirm its own proposal.

The mounted primitive tests also run actual FastAPI routing and real BrowserAdmission/ArboraBrowserAuthority with a synthetic issuer. It returns a fixture string, not a generated credential. They verify exact original session preservation, successful same-task dispatch and revocation during body receipt. They check ambiguity refusal before issuer use, cleanup and propagation of post-dispatch errors. Outer admission before a mount refuses because the immutable routing context changes. A fresh live issuer and installed WebUI remain untested.

`tests/webui_host/test_canonical_browser_composition.py` exercises the actual WebUI application factory with the guarded host boundary and real admission owner, using a TestModel, synthetic issuer facts and synthetic native runtime. One read traverses the real shared invocation pipeline; forged authority parameters are rejected by its existing validation. Other cases cover body-await revocation, absent cookie/CSRF, wrong origin, legacy effect and prefix-confusion refusal, host-owned auth routing and liveness. No WebUI grant is minted. Source acceptance does not establish deployed security or complete identity-mode features.

Canonical actual-factory negative cases cover oversized chunked and understated-length bodies stopping at the first over-limit chunk. They cover declared oversize and ambiguous framing before issuance or body receipt. They check provider HTTP and validation-detail masking and configured rate rejection with Retry-After. They verify capacity overflow without issuance and cancellation releasing capacity. Re-run these with installed qualified dependencies before activation; source tests use synthetic issuer/runtime facts only.

A non-loopback factory case with no explicit rate verifies the canonical rate and burst equal WebUI's positive resolved defaults even while Arbora's separate setting remains zero. Configuration changes are test-local monkeypatches; no listener or production security settings are modified.

## Exact source test bindings

| Child | Source evidence or remaining acceptance |
|---|---|
| ARBORA-IDENTITY-R004.7.1 | Mode settings and factory refusal tests in `tests/webui_host/test_session_boundary.py`. |
| ARBORA-IDENTITY-R004.7.2 | Installed startup with real providers remains open. |
| ARBORA-IDENTITY-R004.4.1 | Routing, admission refusal and cleanup tests in `tests/webui_host/test_session_boundary.py`. |
| ARBORA-IDENTITY-R004.4.2 | Real installed browser lifecycle and WebSocket identity remain open. |
| ARBORA-IDENTITY-R004.5.1 | Private caller, mounted dispatch and race tests in `tests/api/test_browser_invocation_fence.py`. |
| ARBORA-IDENTITY-R004.5.2 | Actual-factory safety tests in `tests/webui_host/test_canonical_browser_composition.py`. |
| ARBORA-IDENTITY-R004.5.3 | Installed providers, native effect journals and streaming qualification remain open. |

Only the four source children have test markers in this candidate. Broad parents and installed/native siblings have no new delivery markers.

## Explicit tokenless local admission (ARBORA-IDENTITY-R004.3)

`tests/security/test_anonymous_mode.py` exercises the public ASGI identity boundary and canonical HTTP caller projection. It covers immutable mode activation, strict bind/Host/Origin/credential admission, and graph-pool mode isolation. It tests verified carrier API rejection, exact anonymous caller invariants, human/service operation refusal, and honest effect-journal provenance. These focused tests do not substitute for native EG or actual TUI acceptance.

Native acceptance must also provision a fresh none-mode store through the official CLI and serve actual MCP/REST/A2A requests through Arbora. It must persist and restart graph state and preserve effect idempotency. It must run the real TUI against a deterministic local model. A separately provisioned authenticated store must then pass corresponding operations and reject missing credentials. Neither suite may bypass contract admission or operation approvals.

`tests/test_real_anonymous_boot.py` is the native, credential-free real serving gate. It runs the engine of the installed medulla package, whose embedded contract must match the installed client and the generated Arbora descriptors. It uses official first-start provisioning and checks REST, MCP, forbidden credentials/origins, and actual installed TUI A2A chat. The simulated model echoes a unique prompt nonce; separate model receipts and persisted task artifacts must match the Tuig-rendered response. Without an engine it fails. Fullscreen native/Python PTY, restart, and authenticated-mode acceptance remain additional release gates.

PolicyGate regression coverage admits an exact anonymous caller for an ordinary scoped operation. It refuses forged objects, disabled mode, human/service rules, and missing scopes. An enabled PDP denial remains a denial; successful real REST and MCP queries must exercise this gate rather than only the A2A chat path.

The co-service fixture in `tests/webui_host/test_webui_contact_delivery.py` preserves both composition paths after browser discovery integration. It checks explicit mode forwarding to a synthetic WebUI factory and the exact browser service's owner-loop binding before serving. Existing runtime tests check binding cleanup on shutdown. These checks do not qualify installed authentication providers.

Canonical factory safety tests both the verifier-required host-bound entry point and explicit EG selection. The installed factory exercises every required-mode dispatch case. It must refuse unsupported explicit EG requests before issuance or dispatch. Separate mode-compatibility tests verify explicit none/EG/OIDC forwarding with the companion factory and refusal with an older installed factory. Unsupported explicit modes stay unavailable; this is not a production fallback.

## Local browser admission prerequisites (R004.6)

`tests/browser_control/test_local_browser_transport.py` checks the distinct,
explicitly configured transport. It preserves canonical anonymous identity and
raw Origin refusal. It covers exact Origin/Host, loopback peers, schemes,
credential/proxy refusal and mode checks on every request. It grants no authority.

`tests/access/test_action_policy_source.py` checks the canonical policy owner's
strict configured-source revision. It covers normalization, absent/fallback and
incomplete sources, same-snapshot evaluation, and source changes during audit or
caller waits. Exact policy requests bind the revision into their existing digest.
These prerequisite tests do not qualify the full attended browser path.

`tests/access/test_action_policy_source_async.py` checks same-loop source reads.
Released-native checks compare revisions and exercise public query decoding.
Cancellation checks require file-worker completion before task completion.
Source substitution, caller liveness and redacted failures must refuse.
These tests do not qualify factory admission, effects or shared-pool coexistence.

The isolated owner tests exercise genuine native lease issue, read and retirement.
They check scope/task substitution, cancellation, source changes and native revocation.
Retained file work must preserve all occupied capacity slots through cancellation.
Repeated same-loop owner checks must not reproduce pending-reader warnings.
No fixture or native lease JSON establishes factory or operation authority.

## Local anonymous text execution

- `ARBORA-IDENTITY-R004.9`: Verify all source, installed and recovery children.
- `ARBORA-IDENTITY-R004.9.1`: Use the public native client and actual constrained harness with simulated transports. Assert one model request for duplicate sends and conflict on changed input. Check no tools, no inherited session and exact graph and lease binding. Require native completion proof before success.
- `ARBORA-IDENTITY-R004.9.2`: Run the served local transport against the installed native engine. Exercise concurrent sends, restart, cancellation, policy withdrawal and authenticated regression.
- `ARBORA-IDENTITY-R004.9.3`: Recover the exact answer from supported owner-bound storage after restart. A usage receipt and a digest alone must not become answer text.

- `ARBORA-IDENTITY-R004.9.3.1`: Recreate the service over stored native fixtures. Return the same committed answer without a second model request. Refuse altered content and malformed references. Exercise encoded and map property results.
- `ARBORA-IDENTITY-R004.9.3.2`: Repeat restart recovery with installed native processes and the constrained sender. Source fixtures are not installed proof.

## Entries added for rows without a prior entry

| Test ID | Requirement | Expected observation |
|---|---|---|
| T-ARBORA-IDENTITY-R030.1 | ARBORA-IDENTITY-R030.1 | Test: `tests/identity/test_clients_enroll.py::test_enroll_stores_secret_in_vault_and_prints_none` and `::test_existing_name_refuses_without_change`. |
| T-ARBORA-IDENTITY-R030.2 | ARBORA-IDENTITY-R030.2 | Test: `tests/identity/test_arbora_token.py::test_token_is_cached_until_near_expiry_and_stderr_is_clean`. |
| T-ARBORA-IDENTITY-R030.3 | ARBORA-IDENTITY-R030.3 | Test: `tests/identity/test_protected_resource_metadata.py::test_unauthenticated_request_points_at_metadata`. |
| T-ARBORA-IDENTITY-R030.4 | ARBORA-IDENTITY-R030.4 | Test: `tests/identity/test_client_contract_served.py::test_deleted_native_client_is_recreated_and_readiness_follows`. A fake identity provider admin interface loses the native client. The next interval recreates it with the declared redirect URIs and default scopes. `/health/ready` reports `identity: degraded` until it does, then `identity: ready`. |
| T-ARBORA-IDENTITY-R030.4.1 | ARBORA-IDENTITY-R030.4.1 | Test: `tests/identity/test_client_contract.py::test_native_client_is_public_pkce_with_declared_scopes` and `::test_render_is_idempotent_and_touches_only_declared_items` (L1). |
| T-ARBORA-IDENTITY-R030.4.2 | ARBORA-IDENTITY-R030.4.2 | Test: `tests/identity/test_client_contract_machine.py::test_legal_edge` (L1), one parameter id per edge `c01` to `c09`. `::test_every_illegal_pair_is_refused` (L1) covers the 21 pairs and the failed `contract_matches` guard, and asserts the code and the three fields. `::test_backoff_from_degraded_and_interval_from_converged` (L2) uses a fake clock and a seeded generator. |
| T-ARBORA-IDENTITY-R030.4.3 | ARBORA-IDENTITY-R030.4.3 | Test: `tests/observability/test_identity_contract_readiness.py::test_identity_check_follows_contract_state` (L2). |
| T-ARBORA-IDENTITY-R030.4.4 | ARBORA-IDENTITY-R030.4.4 | Test: `tests/identity/test_client_contract_served.py::test_degraded_contract_keeps_registration_in_metadata` (L3). |
| T-ARBORA-IDENTITY-R030.4.5 | ARBORA-IDENTITY-R030.4.5 | Test: `tests/ontology/test_client_contract_machine_description.py::test_classes_roll_up_to_the_core_classes` (L2). |
| T-ARBORA-IDENTITY-R030.4.6 | ARBORA-IDENTITY-R030.4.6 | Test: `tests/identity/test_client_contract.py::test_reconcile_command_prints_state_and_exit_code` (L2). |
| T-ARBORA-IDENTITY-R030.4.7 | ARBORA-IDENTITY-R030.4.7 | Test: `tests/identity/test_client_contract.py::test_native_redirects_and_scopes_follow_the_profile_table` (L2). (planned) |
| T-ARBORA-IDENTITY-R030.4.8 | ARBORA-IDENTITY-R030.4.8 | Test: `tests/identity/test_native_signin_scopes.py::test_metadata_scopes_supported_equal_the_native_contract_scopes`, `::test_challenge_carries_the_same_scope_list` and `::test_advertising_scopes_does_not_require_them` (L1). `::test_served_sign_in_that_follows_the_advertised_scopes_gets_an_offline_token` (L3). |
| T-ARBORA-IDENTITY-R030.4.9 | ARBORA-IDENTITY-R030.4.9 | Test: `tests/identity/test_native_signin_scopes.py::test_readiness_reports_each_identity_state` (L1). |

## Entries added for rows without a prior entry

| Test ID | Requirement | Expected observation |
|---|---|---|
| T-ARBORA-IDENTITY-R001 | ARBORA-IDENTITY-R001 | Test: `tests/api/test_access_ops.py::test_elevation_ops_reach_engine_on_http_and_mcp` (L3) and `::test_self_and_delegated_approval_denied` (L3), both through the registry `invoke` with a loopback medulla engine. |
| T-ARBORA-IDENTITY-R002.2 | ARBORA-IDENTITY-R002.2 | A test onboards a fixture engine and connector and asserts the session allowlist equals the union of served scopes with their classes. A test refuses a class conflict. A source scan finds no `scopes.json` read. |
| T-ARBORA-IDENTITY-R003 | ARBORA-IDENTITY-R003 | Test: `tests/identity/test_issuer.py::test_discovery_jwks_stable_subject_and_bounded_overlap_rotation` (L3) over HTTP. |
| T-ARBORA-IDENTITY-R004.2 | ARBORA-IDENTITY-R004.2 | Test: `tests/identity/test_anonymous_none_mode_served.py::test_indicators_appear_in_initialize_and_doctor` (L3). It asserts the banner in the MCP initialize reply and the `ops.doctor` result, and its absence in authenticated mode. |
| T-ARBORA-IDENTITY-R005.2 | ARBORA-IDENTITY-R005.2 | Test: `tests/identity/test_account_lifecycle_served.py::test_register_login_change_reset_logout` (L3). It asserts CSRF refusal, rotation on login and privilege change, uniform errors, throttling and revocation. A browser run `tests/qualification/browser/browser_login.mjs` adds L6. |
| T-ARBORA-IDENTITY-R006.2 | ARBORA-IDENTITY-R006.2 | Test: `tests/identity/test_mfa_ceremonies_served.py::test_totp_webauthn_recovery_and_enforced_enrollment` (planned, L3). It asserts valid and replayed TOTP codes, WebAuthn origin and counter checks, single-use recovery codes and enforced enrollment. |
| T-ARBORA-IDENTITY-R007.2 | ARBORA-IDENTITY-R007.2 | Test: `tests/identity/test_admin_console_served.py::test_tabs_dry_run_and_mode_transition` (L3). It asserts the dry-run roles, the zero-write dry run, the step order and each refusal. |
| T-ARBORA-IDENTITY-R009.2.3 | ARBORA-IDENTITY-R009.2.3 | Test: `tests/identity/test_oidc_callback_served.py::test_pkce_state_nonce_mapping_and_hinted_logout` (L3). A structural double of the engine and a mock issuer drive each refusal code, the single-use state, an answer in another browser and the hinted logout. |
| T-ARBORA-IDENTITY-R009.3 | ARBORA-IDENTITY-R009.3 | Test: `tests/identity/test_provider_sign_in_real_boot.py::test_a_person_of_the_provider_works_after_the_first_click` (L4). Real engine and a neutral provider. An empty store is set up with the one command; a person signs in, reads and saves without a further step, a write to shared data is refused, and a second store of another provider does not start. Unit tests drive each refusal over a recorded directory. |
| T-ARBORA-IDENTITY-R049 | ARBORA-IDENTITY-R049 | Test: `tests/identity/test_fresh_flow.py::test_one_sign_in_gives_one_proof_for_one_use`. The flow over recorded seals and a provider that signs in whoever comes: one proof for one use; another browser, a changed request, an old or missing `auth_time`, another token and a cancelled sign-in prove nothing, and the ordinary callback leaves the state alone. |
| T-ARBORA-IDENTITY-R010.2.3.2 | ARBORA-IDENTITY-R010.2.3.2 | Test: `tests/identity/test_directory_sync_served.py::test_scheduled_sync_deprovisions_disabled_account` (L3). A fake TLS directory and a recorded engine assert the deprovision, the fraction refusal and the bind-failure skip. |
| T-ARBORA-IDENTITY-R010.2.3.3 | ARBORA-IDENTITY-R010.2.3.3 | Test: `tests/identity/test_directory_sync_apply.py::test_who_left_every_mapped_group_loses_what_the_mapping_gives` (L2) and `tests/identity/test_sessions_end_real_boot.py::test_a_role_that_the_directory_takes_is_not_brought_back_by_an_old_token` (L4). The unit tests assert the limit, the last administrator and each failed answer; the real engine asserts that a role given by the sync is gone after it and that an old token does not bring it back. |
| T-ARBORA-IDENTITY-R010.2.3.4 | ARBORA-IDENTITY-R010.2.3.4 | Test: `tests/identity/test_directory_sync_apply.py::test_who_is_missing_from_the_directory_loses_its_roles` (planned, L2). It asserts that only people whom the record names as the directory's lose roles. |
| T-ARBORA-IDENTITY-R010.2.4 | ARBORA-IDENTITY-R010.2.4 | Test: `tests/qualification/identity/test_live_ldaps.py::test_live_directory_sync_round_trip` (L6). It asserts the role set and the deprovision against the live directory. |
| T-ARBORA-IDENTITY-R011.2.4 | ARBORA-IDENTITY-R011.2.4 | Test: `tests/identity/test_scim_served.py::test_create_update_patch_deactivate_and_foreign_token` (L3). It calls the mounted routes and asserts each flow, each refusal and kept owned data. |
| T-ARBORA-IDENTITY-R012.2.3.2 | ARBORA-IDENTITY-R012.2.3.2 | Test: `tests/identity/test_saml_acs_served.py::test_signed_assertion_yields_principal_and_each_attack_is_refused` (L3). It asserts the stable principal and each refusal code. |
| T-ARBORA-IDENTITY-R012.2.3.3 | ARBORA-IDENTITY-R012.2.3.3 | Test: `tests/identity/test_saml_acs_served.py::test_the_start_sends_one_request_and_marks_the_browser` and `tests/identity/test_saml_acs_served.py::test_an_answer_that_this_browser_did_not_ask_for_opens_no_session` (L3). |
| T-ARBORA-IDENTITY-R012.2.4 | ARBORA-IDENTITY-R012.2.4 | Test: `tests/qualification/identity/test_live_saml.py::test_live_saml_sign_in` (L6). It asserts the authenticated session against the deployed provider. |
| T-ARBORA-IDENTITY-R012.2.5 | ARBORA-IDENTITY-R012.2.5 | Test: `tests/identity/test_saml_reader.py::test_valid_signed_assertion_signs_in_with_no_plugin_installed` (L3). Wrong signature, unsigned, expired and wrapped assertions are each refused. |
| T-ARBORA-IDENTITY-R015 | ARBORA-IDENTITY-R015 | Test: `tests/docs/test_identity_runbook.py::test_documented_commands_and_settings_exist` (L1) parses the document and asserts each name. `tests/qualification/identity/test_runbook_cutover.py::test_runbook_end_to_end` (L6) follows the steps on a test deployment. |
| T-ARBORA-IDENTITY-R016.2 | ARBORA-IDENTITY-R016.2 | Test: `tests/identity/test_mail_sender_served.py::test_reset_request_sends_one_use_email` (L3). A loopback SMTP sink asserts one message, a working single-use link and a replay refusal. |
| T-ARBORA-IDENTITY-R017.2 | ARBORA-IDENTITY-R017.2 | Test: `tests/identity/test_bearer_tenant_ingress.py::test_every_entry_point_is_denied_without_valid_token` (L3). It asserts a denial for a missing, expired and wrong-audience token on each entry point, and no unsigned retry. |
| T-ARBORA-IDENTITY-R017.3 | ARBORA-IDENTITY-R017.3 | Test: `tests/identity/test_bearer_model.py::test_profile_and_verified_bearer_round_trip_and_refuse_blank_tenant` (L1). Verified by the root slice test `tests/identity/test_bearer_tenant_ingress.py::test_served_stateless_bearer_requires_tenant`. |
| T-ARBORA-IDENTITY-R017.4 | ARBORA-IDENTITY-R017.4 | Test: `tests/identity/test_bearer_verification.py::test_check_order_and_cookie_cannot_rescue_bearer` (L2). Verified by the root slice test `tests/identity/test_bearer_tenant_ingress.py::test_served_stateless_bearer_requires_tenant`. |
| T-ARBORA-IDENTITY-R017.5 | ARBORA-IDENTITY-R017.5 | Test: `tests/identity/test_bearer_tenant_ingress.py::test_served_stateless_bearer_requires_tenant` (L3). It asserts both entry points call `verify_bearer` and refuse when the authority is down. |
| T-ARBORA-IDENTITY-R017.6 | ARBORA-IDENTITY-R017.6 | Test: `tests/identity/test_bearer_tenant_ingress.py::test_served_stateless_bearer_requires_tenant` (L3). It asserts each code and zero handler calls. |
| T-ARBORA-IDENTITY-R017.7 | ARBORA-IDENTITY-R017.7 | Test: `tests/identity/test_bearer_evidence.py::test_audit_event_fields_and_no_token_text` (L3). It asserts the fields, the source tag and the absence of token text. |
| T-ARBORA-IDENTITY-R017.8 | ARBORA-IDENTITY-R017.8 | Test: `tests/identity/test_bearer_tenant_ingress.py::test_served_stateless_bearer_requires_tenant` (L3). It runs the cases above through the served invocation. |
| T-ARBORA-IDENTITY-R019.1 | ARBORA-IDENTITY-R019.1 | Test: `tests/access/test_resource_grants.py::test_models_round_trip_and_refuse_unknown_protocol` (L1). Verified by the root slice test `tests/identity/test_resource_protocol_access.py::test_served_protocol_grants_default_deny`. |
| T-ARBORA-IDENTITY-R019.2 | ARBORA-IDENTITY-R019.2 | Test: `tests/access/test_resource_grants.py::test_evaluate_matches_all_dimensions_and_expires` (L2). Verified by the root slice test `tests/identity/test_resource_protocol_access.py::test_served_protocol_grants_default_deny`. |
| T-ARBORA-IDENTITY-R019.3 | ARBORA-IDENTITY-R019.3 | Test: `tests/identity/test_resource_protocol_access.py::test_served_protocol_grants_default_deny` (L3). Fixture connectors record connection attempts and the test asserts zero attempts on each refusal. |
| T-ARBORA-IDENTITY-R019.4 | ARBORA-IDENTITY-R019.4 | Test: `tests/identity/test_resource_protocol_access.py::test_served_protocol_grants_default_deny` (L3). It asserts each internal code, the shared public code and zero upstream connections. |
| T-ARBORA-IDENTITY-R019.5 | ARBORA-IDENTITY-R019.5 | Test: `tests/identity/test_resource_protocol_access.py::test_evidence_joins_decision_and_enforcement` (L3). It asserts the joined fields and the absence of payloads. |
| T-ARBORA-IDENTITY-R019.6 | ARBORA-IDENTITY-R019.6 | Test: `tests/identity/test_resource_protocol_access.py::test_served_protocol_grants_default_deny` (L3). It asserts the permitted attempts and zero attempts for each refusal. |
| T-ARBORA-IDENTITY-R020 | ARBORA-IDENTITY-R020 | Test: `tests/security/test_scope_registry.py::test_exported_domain_scopes_match_the_registry` (L1) asserts each name and class. `tests/api/test_registry_factory.py::test_unapproved_provider_scope_is_not_inferred` (L3) asserts the registry refusal. |
| T-ARBORA-IDENTITY-R023.1 | ARBORA-IDENTITY-R023.1 | Test: `tests/access/test_credential_use.py::test_models_round_trip_and_refuse_supplied_actor` (L1). Verified by the root slice test `tests/identity/test_scoped_credential_reuse.py::test_served_pkce_reuse_and_refusal`. |
| T-ARBORA-IDENTITY-R023.2 | ARBORA-IDENTITY-R023.2 | Test: `tests/access/test_credential_use.py::test_resolve_scoped_reuse_and_single_refresh` (L2). Verified by the root slice test `tests/identity/test_scoped_credential_reuse.py::test_served_pkce_reuse_and_refusal`. |
| T-ARBORA-IDENTITY-R023.3 | ARBORA-IDENTITY-R023.3 | Test: `tests/identity/test_scoped_credential_reuse.py::test_served_pkce_reuse_and_refusal` (L3). It asserts the call chain through `authorize` and `oauth_callback`. |
| T-ARBORA-IDENTITY-R023.4 | ARBORA-IDENTITY-R023.4 | Test: `tests/identity/test_scoped_credential_reuse.py::test_served_pkce_reuse_and_refusal` (L3). It asserts each code, the clean error text and zero backend effect. |
| T-ARBORA-IDENTITY-R023.5 | ARBORA-IDENTITY-R023.5 | Test: `tests/identity/test_scoped_credential_reuse.py::test_evidence_fields_and_redaction` (L3). It asserts the fields and the absence of secrets. |
| T-ARBORA-IDENTITY-R023.6 | ARBORA-IDENTITY-R023.6 | Test: `tests/identity/test_scoped_credential_reuse.py::test_served_pkce_reuse_and_refusal` (L3). It asserts the cases above through the served invocation. |
| T-ARBORA-IDENTITY-R024 | ARBORA-IDENTITY-R024 | Test: `tests/qualification/identity/test_live_oidc.py::test_live_oidc_sign_in` (L6) runs the script against a test realm and asserts exit 0 and the session principal. `tests/qualification/identity/test_live_keycloak.py::test_people_of_a_real_keycloak_sign_in_renew_and_are_locked_out` (L6) makes a realm in a throwaway Keycloak and goes the whole way: sign-in, a chat, a renewed token, sign-out, the end of all sessions and a lock-out. `tests/identity/test_identity_probe_script.py::test_script_output_holds_no_secret` (L1) asserts redaction. |
| T-ARBORA-IDENTITY-R025 | ARBORA-IDENTITY-R025 | Test: `tests/api/test_registry_factory.py::test_identity_operations_are_registered` (L3). It asserts the registered ids and that a contract without `identity:admin` raises `EgContractError`. |
| T-ARBORA-IDENTITY-R013.1 | ARBORA-IDENTITY-R013.1 | Test: `tests/identity/test_identity_cli.py::test_claim_and_link_claim_typed_results` (L3). It runs `main` with a recorded engine and asserts the JSON result and each refusal code. |
| T-ARBORA-IDENTITY-R013.2 | ARBORA-IDENTITY-R013.2 | Test: `tests/identity/test_identity_cli.py::test_transition_and_reset` (L3). It asserts the typed results, token shown once, key overlap and session revocation. |
| T-ARBORA-IDENTITY-R013.3 | ARBORA-IDENTITY-R013.3 | Test: `tests/identity/test_identity_doctor.py::test_doctor_fails_for_exposed_mode_and_generated_secret` (L3). It calls `ops.doctor` over HTTP and asserts both failing checks. |
| T-ARBORA-IDENTITY-R013.4 | ARBORA-IDENTITY-R013.4 | Test: `tests/identity/test_first_approver.py::test_the_first_approver_is_shown_added_and_read_back`, `::test_a_refused_request_changes_nothing` and `::test_only_the_host_command_reaches_it` (L1). They run the command against a recorded directory and assert the changes, each refusal code and that no served module reaches it. |
| T-ARBORA-IDENTITY-R013.5 | ARBORA-IDENTITY-R013.5 | Test: `tests/identity/test_host_commands_real_boot.py::test_first_administrator_and_first_approver_of_a_fresh_installation` (L4) runs the commands on a terminal beside a served arbora with the generated roles on a fresh store. `tests/identity/test_run_credential.py::test_a_run_holds_only_what_its_command_needs` and `::test_a_run_ends_after_its_time` (L1) assert scopes and end. |
| T-ARBORA-IDENTITY-R013.6 | ARBORA-IDENTITY-R013.6 | Test: `tests/identity/test_setup_state.py::test_only_an_unclaimed_store_is_told_and_a_claimed_one_is_asked_once`, `::test_an_engine_that_does_not_answer_tells_nothing_and_is_asked_again` and `::test_the_session_answer_of_a_visitor_holds_exactly_one_more_field` (L1). |
| T-ARBORA-IDENTITY-R013.7 | ARBORA-IDENTITY-R013.7 | Test: `tests/identity/test_first_approver.py::test_another_approver_is_recorded_first_and_the_present_ones_are_told`, `::test_another_approver_needs_the_option_and_the_typed_person` and `::test_nothing_changes_without_the_audit_event` (L1). |
| T-ARBORA-IDENTITY-R013.8 | ARBORA-IDENTITY-R013.8 | Test: `tests/identity/test_broker_entry.py` (L1) for the entry, its one right, the completed run and each refusal. `tests/identity/test_provider_sign_in_real_boot.py::test_arbora_starts_without_the_provider_and_signs_in_when_it_is_back` (L4) signs in on a fresh store over the real engine, also after a restart. |
| T-ARBORA-IDENTITY-R014.1 | ARBORA-IDENTITY-R014.1 | Test: `tests/api/test_identity_mode_ops.py::test_transition_round_trip_over_http_and_mcp` (L3) invokes the operation through the registry over HTTP and MCP against a loopback engine. |
| T-ARBORA-IDENTITY-R018.1 | ARBORA-IDENTITY-R018.1 | Test: `tests/api/test_identity_ops.py::test_module_declares_every_operation_with_scopes_and_effects` (L1). Verified by the root slice test `tests/identity/test_identity_ops_served.py::test_each_identity_operation_and_admin_gate`. |
| T-ARBORA-IDENTITY-R018.2 | ARBORA-IDENTITY-R018.2 | Test: `tests/identity/test_identity_ops_served.py::test_self_operations_see_only_own_record` (L3). It asserts own-only rows and the refusal code. |
| T-ARBORA-IDENTITY-R018.3 | ARBORA-IDENTITY-R018.3 | Test: `tests/identity/test_identity_ops_served.py::test_user_session_key_and_service_account_operations` (L3). It asserts each operation and the refusal codes. |
| T-ARBORA-IDENTITY-R018.4 | ARBORA-IDENTITY-R018.4 | Test: `tests/identity/test_identity_ops_served.py::test_role_group_provider_operations_and_dry_run_writes_nothing` (L3). It asserts the replaced role set and the zero-write dry run. |
| T-ARBORA-IDENTITY-R018.5 | ARBORA-IDENTITY-R018.5 | Test: `tests/identity/test_identity_ops_served.py::test_policy_mode_issuer_audit_scim_operations` (L3). It asserts each operation and refusal code. |
| T-ARBORA-IDENTITY-R018.6 | ARBORA-IDENTITY-R018.6 | Test: `tests/identity/test_identity_ops_served.py::test_admin_mutations_denied_without_scope_origin_or_fresh_mfa` (L3). It asserts each code and a zero engine-call count. |
| T-ARBORA-IDENTITY-R018.7 | ARBORA-IDENTITY-R018.7 | Test: `tests/identity/test_identity_ops_served.py::test_http_and_mcp_parity_and_cross_tenant_negative` (L3). It asserts equal results per operation and a cross-tenant negative case. |
| T-ARBORA-IDENTITY-R019.7 | ARBORA-IDENTITY-R019.7 | Test: `tests/api/test_access_ops.py::test_approvals_operations_registered_and_self_approval_denied` (L3). It asserts the four registered operations, the scopes and the refusal over HTTP and MCP. |
| T-ARBORA-IDENTITY-R019.8 | ARBORA-IDENTITY-R019.8 | Test: `tests/access/test_approval_leases.py::test_held_action_files_one_control_lease_and_no_graph_node`, `::test_one_approval_allows_one_execution_of_exactly_that_action`, `::test_a_hold_that_cannot_be_filed_fails_closed` (L2); `tests/test_real_boot.py::test_a_held_pack_import_queues_an_approval_lease` (L4, installed engine). A held action files one item, uses it again for the same request, runs once after a counting approval, and fails closed when it cannot be filed. |
| T-ARBORA-IDENTITY-R019.9 | ARBORA-IDENTITY-R019.9 | Test: `tests/access/test_approval_leases.py::test_the_fleet_routes_are_the_served_operations`, `::test_the_inbox_shows_who_approved_what` (L2). The fleet routes answer what the served operations answer. |
| T-ARBORA-IDENTITY-R651 | ARBORA-IDENTITY-R651 | Test: `tests/api/test_access_ops.py::test_share_grant_and_revoke_reach_engine` (L3) over HTTP and MCP with a loopback medulla engine. |
| T-ARBORA-IDENTITY-R019.8 | ARBORA-IDENTITY-R019.8 | Test: `tests/access/test_approval_leases.py::test_held_action_files_one_control_lease_and_no_graph_node`, `::test_granted_probe_needs_a_consumed_unexpired_lease_of_the_same_digest`, `::test_issue_refusal_fails_the_hold_closed` (L2); `tests/test_real_boot.py::test_a_held_pack_import_queues_an_approval_lease` (L4, installed engine). A held action files one `action.approval` lease, reuses it for the same request, is authorized only by a consumed unexpired lease of its digest, and fails closed when the engine refuses. |
| T-ARBORA-IDENTITY-R019.9 | ARBORA-IDENTITY-R019.9 | Test: `tests/access/test_approval_leases.py::test_fleet_list_and_grant_use_the_approval_leases` (L2); `tests/access/test_action_policy.py::test_approval_decision_writes_through_the_session`, `::test_approval_decision_refusals` (L2); `tests/access/test_policy_state.py::test_served_approval_decides_only_under_a_verified_session` (L2). The fleet routes and the governance tool list and decide `action.approval` leases and write no graph node. |
| T-ARBORA-IDENTITY-R651 | ARBORA-IDENTITY-R651 | Test: `tests/api/test_access_ops.py::test_share_grant_and_revoke_reach_engine` (L1) calls the handlers, and `tests/api/test_pending_engine_scopes.py::test_a_share_process_or_ownership_op_refuses_naming_its_medulla_row` (L1) observes the refusal. Planned (L3): HTTP and MCP on a started arbora with an engine that serves `access:share`. |
| T-ARBORA-IDENTITY-R652 | ARBORA-IDENTITY-R652 | Test: `tests/api/test_access_ops.py::test_ownership_apply_requires_approval` (L3) over HTTP and MCP with a loopback medulla engine. |
| T-ARBORA-IDENTITY-R653 | ARBORA-IDENTITY-R653 | Test: `tests/security/test_log_traceback_redaction.py` and `tests/mcp_server/backing/test_oauth_log_hygiene.py` (L2) prove a logged traceback and the OAuth log lines carry no token material. |

## Planned tests

Each test below is named by its requirement row, has no running implementation yet, and is written with the row. No pass is inferred.

| Test | Requirements | Level and fixture | Positive result | Negative / boundary result |
|---|---|---|---|---|
| PT-001 | ARBORA-IDENTITY-R001 | `tests/api/test_access_ops.py::test_elevation_ops_reach_engine_on_http_and_mcp` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-002 | ARBORA-IDENTITY-R002.1 | `tests/security/test_scope_registry.py::test_the_registry_is_the_installed_engine_catalog_scopes` | The result the row states holds. | Each refusal the row states is returned. |
| PT-003 | ARBORA-IDENTITY-R002.2 | `tests/security/test_scope_registry.py::test_handshake_scopes_form_the_session_allowlist`, `::test_a_class_conflict_refuses_the_server_and_registers_none_of_it`, `::test_a_served_connector_scope_reaches_the_session_allowlist_and_a_conflict_refuses` and `::test_no_packaged_scope_file_or_generator_remains` | The result the row states holds. | Each refusal the row states is returned. |
| PT-004 | ARBORA-IDENTITY-R003 | `tests/identity/test_issuer.py::test_discovery_jwks_stable_subject_and_bounded_overlap_rotation` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-005 | ARBORA-IDENTITY-R004 | `tests/identity/test_anonymous_none_mode_served.py::test_none_mode_serves_loopback_only` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-006 | ARBORA-IDENTITY-R004.2 | `tests/identity/test_anonymous_none_mode_served.py::test_indicators_appear_in_initialize_and_doctor` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-007 | ARBORA-IDENTITY-R004.4 | `tests/identity/test_browser_session_adapter_served.py::test_revoked_session_refuses_before_forwarding` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-008 | ARBORA-IDENTITY-R004.4.2 | `tests/qualification/identity/test_installed_browser_lifecycle.py::test_login_renew_rotate_logout_revoke` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-009 | ARBORA-IDENTITY-R004.5 | `tests/identity/test_dispatch_fence_served.py::test_each_authority_change_refuses_before_dispatch` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-010 | ARBORA-IDENTITY-R004.5.3 | `tests/qualification/identity/test_installed_dispatch.py::test_stream_closes_on_revocation` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-011 | ARBORA-IDENTITY-R004.6 | `tests/identity/test_local_person_mode.py::test_a_write_needs_only_its_confirmation` (planned) | A confirmed write runs once. | A write without a confirmation, with a changed parameter or confirmed by the run that proposed it is refused. |
| PT-011 | ARBORA-IDENTITY-R004.6 | `tests/security/test_local_access.py::test_the_local_person_holds_every_scope` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-012 | ARBORA-IDENTITY-R004.7 | `tests/identity/test_identity_mode_composition.py::test_mode_selection_fails_closed` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-013 | ARBORA-IDENTITY-R004.7.2 | `tests/qualification/identity/test_installed_modes.py::test_each_mode_starts_or_fails_closed` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-014 | ARBORA-IDENTITY-R004.8 | `tests/a2a/test_anonymous_task_reads_served.py::test_native_owner_checks_anonymous_tasks` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-015 | ARBORA-IDENTITY-R004.9 | `tests/identity/test_anonymous_text_send_served.py::test_bounded_text_send_without_session` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-016 | ARBORA-IDENTITY-R004.9.2 | `tests/qualification/identity/test_installed_anonymous_text.py::test_full_served_path` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-017 | ARBORA-IDENTITY-R004.9.3 | `tests/identity/test_anonymous_text_send_served.py::test_replay_returns_stored_answer` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-018 | ARBORA-IDENTITY-R004.9.3.2 | `tests/qualification/identity/test_installed_answer_recovery.py::test_replay_survives_restarts` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-019 | ARBORA-IDENTITY-R005 | `tests/identity/test_account_lifecycle_served.py::test_register_login_change_reset_logout` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-020 | ARBORA-IDENTITY-R006 | `tests/identity/test_mfa_ceremonies_served.py::test_totp_webauthn_recovery_and_enforced_enrollment` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-021 | ARBORA-IDENTITY-R007 | `tests/identity/test_admin_console_served.py::test_tabs_dry_run_and_mode_transition` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-022 | ARBORA-IDENTITY-R009 | `tests/identity/test_oidc_callback_served.py::test_pkce_state_nonce_mapping_and_hinted_logout` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-023 | ARBORA-IDENTITY-R010 | `tests/identity/test_directory_sync_served.py::test_scheduled_sync_deprovisions_disabled_account` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-024 | ARBORA-IDENTITY-R010.2.4 | `tests/qualification/identity/test_live_ldaps.py::test_live_directory_sync_round_trip` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-025 | ARBORA-IDENTITY-R011 | `tests/identity/test_scim_served.py::test_create_update_patch_deactivate_and_foreign_token` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-026 | ARBORA-IDENTITY-R012 | `tests/identity/test_saml_acs_served.py::test_signed_assertion_yields_principal_and_each_attack_is_refused` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-027 | ARBORA-IDENTITY-R012.2.4 | `tests/qualification/identity/test_live_saml.py::test_live_saml_sign_in` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-028 | ARBORA-IDENTITY-R013 | `tests/identity/test_identity_cli.py::test_each_command_returns_typed_result` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-029 | ARBORA-IDENTITY-R013.1 | `tests/identity/test_identity_cli.py::test_claim_and_link_claim_typed_results` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-030 | ARBORA-IDENTITY-R013.2 | `tests/identity/test_identity_cli.py::test_transition_and_reset` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-031 | ARBORA-IDENTITY-R013.3 | `tests/identity/test_identity_doctor.py::test_doctor_fails_for_exposed_mode_and_generated_secret` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-032 | ARBORA-IDENTITY-R014 | `tests/identity/test_rbac_oracle_served.py::test_decisions_identical_across_modes_and_round_trip` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-033 | ARBORA-IDENTITY-R014.1 | `tests/api/test_identity_mode_ops.py::test_transition_round_trip_over_http_and_mcp` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-034 | ARBORA-IDENTITY-R015 | `tests/docs/test_identity_runbook.py::test_documented_commands_and_settings_exist` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-035 | ARBORA-IDENTITY-R015 | `tests/qualification/identity/test_runbook_cutover.py::test_runbook_end_to_end` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-036 | ARBORA-IDENTITY-R016 | `tests/identity/test_mail_capability.py::test_affordances_follow_adapter_and_reset_body_is_uniform` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-037 | ARBORA-IDENTITY-R016.2 | `tests/identity/test_mail_sender_served.py::test_reset_request_sends_one_use_email` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-038 | ARBORA-IDENTITY-R017 | `tests/identity/test_bearer_tenant_ingress.py::test_served_stateless_bearer_requires_tenant` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-039 | ARBORA-IDENTITY-R017.2 | `tests/identity/test_bearer_tenant_ingress.py::test_every_entry_point_is_denied_without_valid_token` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-040 | ARBORA-IDENTITY-R017.3 | `tests/identity/test_bearer_model.py::test_profile_and_verified_bearer_round_trip_and_refuse_blank_tenant` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-041 | ARBORA-IDENTITY-R017.4 | `tests/identity/test_bearer_verification.py::test_check_order_and_cookie_cannot_rescue_bearer` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-042 | ARBORA-IDENTITY-R017.7 | `tests/identity/test_bearer_evidence.py::test_audit_event_fields_and_no_token_text` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-9190 | ARBORA-IDENTITY-R017.10 | `tests/security/test_connector_identity.py::test_the_token_of_a_deployed_connector_names_it`, `tests/security/test_connector_identity.py::test_every_other_token_is_refused`, `tests/security/test_connector_identity.py::test_unreadable_keys_refuse`, `tests/security/test_connector_identity.py::test_an_ambiguous_or_open_declaration_refuses_the_start` | The token of a deployed connector names it. | Every other token is refused, and unreadable keys refuse. |
| PT-043 | ARBORA-IDENTITY-R018 | `tests/identity/test_identity_ops_served.py::test_each_identity_operation_and_admin_gate` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-044 | ARBORA-IDENTITY-R018.1 | `tests/api/test_identity_ops.py::test_module_declares_every_operation_with_scopes_and_effects` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-045 | ARBORA-IDENTITY-R018.2 | `tests/identity/test_identity_ops_served.py::test_self_operations_see_only_own_record` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-046 | ARBORA-IDENTITY-R018.3 | `tests/identity/test_identity_ops_served.py::test_user_session_key_and_service_account_operations` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-047 | ARBORA-IDENTITY-R018.4 | `tests/identity/test_identity_ops_served.py::test_role_group_provider_operations_and_dry_run_writes_nothing` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-048 | ARBORA-IDENTITY-R018.5 | `tests/identity/test_identity_ops_served.py::test_policy_mode_issuer_audit_scim_operations` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-049 | ARBORA-IDENTITY-R018.6 | `tests/identity/test_identity_ops_served.py::test_admin_mutations_denied_without_scope_origin_or_fresh_mfa` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-050 | ARBORA-IDENTITY-R018.7 | `tests/identity/test_identity_ops_served.py::test_http_and_mcp_parity_and_cross_tenant_negative` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-051 | ARBORA-IDENTITY-R019 | `tests/api/test_access_ops.py::test_rest_and_mcp_return_identical_decisions_and_deny_self_approval` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-052 | ARBORA-IDENTITY-R019 | `tests/api/test_access_served.py::test_surfaces_agree_and_self_approval_denied` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-053 | ARBORA-IDENTITY-R019.1 | `tests/access/test_resource_grants.py::test_models_round_trip_and_refuse_unknown_protocol` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-054 | ARBORA-IDENTITY-R019.1 | `tests/identity/test_resource_protocol_access.py::test_served_protocol_grants_default_deny` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-055 | ARBORA-IDENTITY-R019.2 | `tests/access/test_resource_grants.py::test_evaluate_matches_all_dimensions_and_expires` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-056 | ARBORA-IDENTITY-R019.5 | `tests/identity/test_resource_protocol_access.py::test_evidence_joins_decision_and_enforcement` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-057 | ARBORA-IDENTITY-R019.7 | `tests/api/test_access_ops.py::test_approvals_operations_registered_and_self_approval_denied` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-107 | ARBORA-IDENTITY-R019.8 | `tests/test_real_boot.py::test_a_held_pack_import_queues_an_approval_lease` | A held import queues one `action.approval` lease against the installed engine. | An engine refusal fails the hold closed. |
| PT-108 | ARBORA-IDENTITY-R019.9 | `tests/access/test_approval_leases.py::test_the_fleet_routes_are_the_served_operations` | The fleet routes list and decide the approval leases. | A refused decision answers the code, the reason and the next step. |
| PT-149 | ARBORA-IDENTITY-R019.10 | `tests/access/test_policy_rule_end.py::test_a_rule_with_an_end_stops_by_itself`, `tests/access/test_policy_rule_end.py::test_an_end_that_is_refused_widens_nothing`, `tests/access/test_policy_rule_end.py::test_a_wider_cap_without_an_end_does_not_apply`, `tests/access/test_policy_rule_end.py::test_a_rule_that_restricts_never_ends`, `tests/access/test_policy_rule_end.py::test_a_cap_that_cannot_be_read_admits_nothing`, `tests/access/test_policy_rule_end.py::test_a_narrower_cap_needs_no_end`, `tests/access/test_policy_rule_end.py::test_a_configured_policy_with_a_refused_end_is_refused`, `tests/test_real_boot_connectors.py::test_the_import_window_holds_the_next_group` | Before the end the wide cap decides, after it the default. | A refused end asks for approval and gives no revision. |
| PT-058 | ARBORA-IDENTITY-R020 | `tests/security/test_scope_registry.py::test_exported_domain_scopes_match_the_registry` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-059 | ARBORA-IDENTITY-R023 | `tests/identity/test_scoped_credential_reuse.py::test_served_pkce_reuse_and_refusal` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-060 | ARBORA-IDENTITY-R023.1 | `tests/access/test_credential_use.py::test_models_round_trip_and_refuse_supplied_actor` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-061 | ARBORA-IDENTITY-R023.2 | `tests/access/test_credential_use.py::test_resolve_scoped_reuse_and_single_refresh` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-062 | ARBORA-IDENTITY-R023.5 | `tests/identity/test_scoped_credential_reuse.py::test_evidence_fields_and_redaction` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-063 | ARBORA-IDENTITY-R024 | `tests/qualification/identity/test_live_oidc.py::test_live_oidc_sign_in` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-064 | ARBORA-IDENTITY-R024 | `tests/identity/test_identity_probe_script.py::test_script_output_holds_no_secret` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-065 | ARBORA-IDENTITY-R025 | `tests/api/test_registry_factory.py::test_identity_operations_are_registered` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-066 | ARBORA-IDENTITY-R026 | `tests/identity/test_client_attribution_served.py::test_two_principals_see_only_their_own_clients` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-067 | ARBORA-IDENTITY-R026.1 | `tests/identity/test_client_session.py::test_fields_required_and_unsigned_principal_rejected` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-068 | ARBORA-IDENTITY-R026.2 | `tests/identity/test_client_session_open.py::test_open_stores_one_record_per_session` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-069 | ARBORA-IDENTITY-R026.3 | `tests/identity/test_run_attribution.py::test_run_record_shows_opening_session_id` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-070 | ARBORA-IDENTITY-R026.4 | `tests/identity/test_run_audit.py::test_one_event_per_run_with_all_fields` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-071 | ARBORA-IDENTITY-R026.5 | `tests/identity/test_list_clients.py::test_user_sees_own_admin_sees_all` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-072 | ARBORA-IDENTITY-R026.6 | `tests/identity/test_principal_parity.py::test_equal_catalog_and_visible_rows` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-073 | ARBORA-IDENTITY-R026.7 | `tests/identity/test_cross_client_denial.py::test_foreign_and_unknown_return_identical_denials` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-074 | ARBORA-IDENTITY-R026.8 | `tests/identity/test_session_inbox_served.py::test_authorized_delivery_and_zero_enqueue_on_refusal` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-075 | ARBORA-IDENTITY-R028 | `tests/fleet/test_delegated_identity_served.py::test_actor_required_tools_succeed_for_a_user` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-076 | ARBORA-IDENTITY-R028.1 | `tests/access/test_delegation.py::test_model_round_trip_and_actor_flag_from_tools_list_meta` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-077 | ARBORA-IDENTITY-R028.2 | `tests/access/test_delegation.py::test_exchange_lifetime_audience_and_expired_caller` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-078 | ARBORA-IDENTITY-R028.4 | `tests/fleet/test_delegated_identity_served.py::test_refusals_make_no_connector_call` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-079 | ARBORA-IDENTITY-R028.5 | `tests/fleet/test_delegated_identity_served.py::test_audit_event_names_exchange_and_holds_no_token` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-080 | ARBORA-IDENTITY-R029 | `tests/mcp_server/test_caller_run_authority.py::test_renewal_stops_on_revocation_and_engine_failure` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-081 | ARBORA-IDENTITY-R029.4 | `tests/security/test_session_reference_claim.py::test_claim_present_for_session_absent_for_api_key` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-082 | ARBORA-IDENTITY-R029.5 | `tests/api/test_session_revocation_routes.py::test_logout_and_revocation_stop_leases` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-083 | ARBORA-IDENTITY-R030 | `tests/identity/test_native_client_auth_served.py::test_enrolled_client_calls_mcp_with_its_own_token` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-084 | ARBORA-IDENTITY-R030.1 | `tests/identity/test_clients_enroll.py::test_enroll_stores_secret_in_vault_and_prints_none` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-085 | ARBORA-IDENTITY-R030.2 | `tests/identity/test_arbora_token.py::test_token_is_cached_until_near_expiry_and_stderr_is_clean` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-086 | ARBORA-IDENTITY-R030.3 | `tests/identity/test_protected_resource_metadata.py::test_unauthenticated_request_points_at_metadata` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-087 | ARBORA-IDENTITY-R651 | `tests/api/test_access_ops.py::test_share_grant_and_revoke_reach_engine` | The result the row states holds. | Each refusal the row states is returned. |
| PT-088 | ARBORA-IDENTITY-R652 | `tests/api/test_access_ops.py::test_ownership_apply_requires_approval` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-089 | ARBORA-IDENTITY-R027.1 | `tests/security/test_credential_lease_machine.py::test_legal_edge`, one parameter id per legal edge `<from>-<event>-<to>` | The result the row states holds. | Each refusal the row states is returned. |
| PT-090 | ARBORA-IDENTITY-R027.2 | `tests/mcp_server/test_process_authority_renewal.py::test_renewal_starts_at_half_lifetime_and_backs_off_with_jitter` | The result the row states holds. | Each refusal the row states is returned. |
| PT-091 | ARBORA-IDENTITY-R027.3 | `tests/mcp_server/test_process_authority_renewal.py::test_outage_longer_than_ttl_recovers_without_restart` | The result the row states holds. | Each refusal the row states is returned. |
| PT-092 | ARBORA-IDENTITY-R027.4 | `tests/security/test_credential_lease_machine.py::test_every_illegal_pair_is_refused_and_state_is_unchanged` | The result the row states holds. | Each refusal the row states is returned. |
| PT-093 | ARBORA-IDENTITY-R027.5 | `tests/observability/test_runtime_health.py::test_readiness_reason_follows_lease_state_with_no_separate_global` | The result the row states holds. | Each refusal the row states is returned. |
| PT-094 | ARBORA-IDENTITY-R027.6 | `tests/ontology/test_credential_lease_machine_description.py::test_every_state_and_transition_rolls_up_to_the_core_classes` | The result the row states holds. | Each refusal the row states is returned. |
| PT-095 | ARBORA-IDENTITY-R027.7 | `tests/mcp_server/test_process_authority_renewal.py::test_supervisor_drives_the_lease_through_an_outage_and_ready_follows` | The result the row states holds. | Each refusal the row states is returned. |
| PT-096 | ARBORA-IDENTITY-R030.4 | `tests/identity/test_client_contract_served.py::test_deleted_native_client_is_recreated_and_readiness_follows` | The result the row states holds. | Each refusal the row states is returned. |
| PT-097 | ARBORA-IDENTITY-R030.4.1 | `tests/identity/test_client_contract.py::test_native_client_is_public_pkce_with_declared_scopes` | The result the row states holds. | Each refusal the row states is returned. |
| PT-098 | ARBORA-IDENTITY-R030.4.2 | `tests/identity/test_client_contract_machine.py::test_legal_edge`, one parameter id per edge `c01` to `c09` | The result the row states holds. | Each refusal the row states is returned. |
| PT-099 | ARBORA-IDENTITY-R030.4.3 | `tests/observability/test_identity_contract_readiness.py::test_identity_check_follows_contract_state` | The result the row states holds. | Each refusal the row states is returned. |
| PT-100 | ARBORA-IDENTITY-R030.4.4 | `tests/identity/test_client_contract_served.py::test_degraded_contract_keeps_registration_in_metadata` | The result the row states holds. | Each refusal the row states is returned. |
| PT-101 | ARBORA-IDENTITY-R030.4.5 | `tests/ontology/test_client_contract_machine_description.py::test_classes_roll_up_to_the_core_classes` | The result the row states holds. | Each refusal the row states is returned. |
| PT-102 | ARBORA-IDENTITY-R030.4.6 | `tests/identity/test_client_contract.py::test_reconcile_command_prints_state_and_exit_code` | The result the row states holds. | Each refusal the row states is returned. |
| PT-103 | ARBORA-IDENTITY-R030.4.8 | `tests/identity/test_native_signin_scopes.py::test_metadata_scopes_supported_equal_the_native_contract_scopes`, `::test_challenge_carries_the_same_scope_list`, `::test_advertising_scopes_does_not_require_them`, `::test_served_sign_in_that_follows_the_advertised_scopes_gets_an_offline_token` | The result the row states holds. | Each refusal the row states is returned. |
| PT-104 | ARBORA-IDENTITY-R030.4.9 | `tests/identity/test_native_signin_scopes.py::test_readiness_reports_each_identity_state` | The result the row states holds. | Each refusal the row states is returned. |
| PT-105 | ARBORA-IDENTITY-R004.7.3 | `tests/webui_host/test_noauth_read_routes.py::test_none_mode_serves_shell_identity_and_app_reads` | The result the row states holds. | Each refusal the row states is returned. |
| PT-106 | ARBORA-IDENTITY-R004.10 | `tests/identity/test_sandbox_principal.py::test_mint_is_sandbox_only_loopback_only_and_single` | The result the row states holds. | Each refusal the row states is returned. |
| PT-107 | ARBORA-IDENTITY-R004.10.1 | `tests/identity/test_sandbox_principal.py::test_second_tenant_principal_cannot_read_the_first_tenants_object` | Two tenants and two credentials exist while the sandbox runs. | A foreign object answers like an absent one; both principals are gone after `down`. |
| PT-109 | ARBORA-IDENTITY-R001.1 | `tests/api/test_access_ops.py::test_generated_schema_types_elevation_params_result_receipt_and_refusals` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-110 | ARBORA-IDENTITY-R006.3 | `tests/identity/test_mfa_self_ops_served.py::test_enroll_totp_webauthn_and_recovery_through_served_operations` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-111 | ARBORA-IDENTITY-R006.4 | `tests/identity/test_mfa_ceremonies_served.py::test_webauthn_begin_issues_a_one_use_challenge_bound_to_the_interim_session` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-113 | ARBORA-IDENTITY-R006.2.1 | `tests/identity/test_mfa_totp_routes.py::test_each_route_forwards_session_tenant_and_code_and_returns_the_engine_answer` | The result the row states holds. | Each refusal the row states is returned. |
| PT-114 | ARBORA-IDENTITY-R006.2.2 | `tests/identity/test_mfa_ceremonies_served.py::test_webauthn_finish_checks_origin_and_counter` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-115 | ARBORA-IDENTITY-R006.2.3 | `tests/identity/test_mfa_ceremonies_served.py::test_recovery_codes_are_single_use_and_enrollment_is_enforced` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-112 | ARBORA-IDENTITY-R018.8 | `tests/identity/test_identity_ops_served.py::test_console_lifecycle_and_audit_export_operations` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-116 | ARBORA-IDENTITY-R031 | `tests/identity/test_client_registrar_served.py::test_declared_clients_converge_through_either_registrar` | The result the row states holds. | Each refusal the row states is returned. |
| PT-117 | ARBORA-IDENTITY-R031.1 | `tests/identity/test_client_registrar.py::test_dynamic_registration_adapter_creates_updates_and_never_logs_the_secret` | The result the row states holds. | Each refusal the row states is returned. |
| PT-118 | ARBORA-IDENTITY-R031.2 | `tests/identity/test_client_registrar.py::test_only_the_realm_admin_adapter_builds_admin_paths` | The result the row states holds. | Each refusal the row states is returned. |
| PT-119 | ARBORA-IDENTITY-R031.3 | `tests/identity/test_client_registrar_served.py::test_declared_clients_converge_through_either_registrar` | The result the row states holds. | Each refusal the row states is returned. |
| PT-120 | ARBORA-IDENTITY-R032 | `tests/fleet/test_audience_forwarding_served.py::test_a_forwarded_call_carries_only_its_own_audience` | The result the row states holds. | Each refusal the row states is returned. |
| PT-121 | ARBORA-IDENTITY-R032.1 | `tests/security/test_forward_credential.py::test_each_mode_binds_the_target_audience_and_expires_within_sixty_seconds` | The result the row states holds. | Each refusal the row states is returned. |
| PT-122 | ARBORA-IDENTITY-R032.2 | `tests/fleet/test_audience_forwarding.py::test_every_fleet_call_path_attaches_the_credential_or_refuses` | The result the row states holds. | Each refusal the row states is returned. |
| PT-123 | ARBORA-IDENTITY-R032.3 | `tests/fleet/test_audience_forwarding_served.py::test_a_forwarded_call_carries_only_its_own_audience` | The result the row states holds. | Each refusal the row states is returned. |
| PT-124 | ARBORA-IDENTITY-R033 | `tests/identity/test_tenant_resolution_served.py::test_a_group_derived_tenant_reaches_the_engine_actor` | The result the row states holds. | Each refusal the row states is returned. |
| PT-125 | ARBORA-IDENTITY-R033.1 | `tests/security/test_tenant_rules.py::test_claim_prefix_and_regex_rules_resolve_in_order_and_refuse_ambiguity` | The result the row states holds. | Each refusal the row states is returned. |
| PT-126 | ARBORA-IDENTITY-R033.2 | `tests/identity/test_tenant_resolution.py::test_no_admission_path_reads_a_tenant_claim_directly` | The result the row states holds. | Each refusal the row states is returned. |
| PT-127 | ARBORA-IDENTITY-R033.3 | `tests/identity/test_tenant_resolution_served.py::test_a_group_derived_tenant_reaches_the_engine_actor` | The result the row states holds. | Each refusal the row states is returned. |
| PT-128 | ARBORA-IDENTITY-R004.1 | `tests/identity/test_local_person_mode.py::test_the_local_person_holds_every_scope` (planned) | The local person calls an administrator and an approver operation. | An agent run does not get the rights of the local person. |
| PT-129 | ARBORA-IDENTITY-R029.4 | `tests/mcp_server/test_caller_run_authority.py::test_run_lease_carries_the_caller_session_ref` | The run lease carries the caller's session reference. | A caller without a reference opens a lease without one. |
| PT-150 | ARBORA-IDENTITY-R017.9 | `tests/security/test_own_credential_at_the_door.py::test_a_connector_cannot_return_the_credential_it_received`, `tests/security/test_own_credential_at_the_door.py::test_an_own_call_is_served_only_with_its_proof`, `tests/security/test_own_credential_at_the_door.py::test_a_proof_ends_and_needs_the_client_secret`, `tests/security/test_own_credential_at_the_door.py::test_the_subject_of_a_minted_token_is_refused_whatever_client_it_names`, `tests/security/test_own_credential_at_the_door.py::test_the_process_credential_mints_the_process_and_opens_no_door`, `tests/security/test_own_credential_at_the_door.py::test_a_person_who_signs_in_through_the_same_client_is_served`, `tests/security/test_own_credential_at_the_door.py::test_no_call_over_the_network_carries_the_proof`, `tests/security/test_own_credential_at_the_door.py::test_the_url_of_the_own_door_gets_no_service_identity`, `tests/security/test_own_credential_at_the_door.py::test_a_token_from_the_bearer_file_opens_no_door`, `tests/security/test_own_credential_at_the_door.py::test_a_token_sent_before_the_file_changed_opens_no_door`, `tests/security/test_own_credential_at_the_door.py::test_a_person_whose_token_is_in_the_bearer_file_is_served`, `tests/security/test_own_credential_at_the_door.py::test_a_process_credential_with_an_address_opens_no_door`, `tests/security/test_own_credential_at_the_door.py::test_the_proof_covers_the_query`, `tests/security/test_own_credential_at_the_door.py::test_the_proof_header_is_redacted_like_the_authorization`, `tests/identity/test_browser_broker.py::test_the_broker_may_be_a_credential_of_arboras_own_client`, `tests/security/test_own_credential_at_the_door.py::test_no_new_door_verifies_a_token_by_itself` | An own call with its proof and a call of another client are served. | The own credential without a proof, with an ended one, with two or with a foreign one gets 401 at each door. |

## Door resource metadata (ARBORA-IDENTITY-R030.3.1)

| Row | Test |
|---|---|
| `ARBORA-IDENTITY-R030.3.1` | Test: `tests/identity/test_protected_resource_metadata.py::test_operation_api_publishes_metadata_and_challenge` (planned). With a public base URL the document names the resource, issuer, scopes and header method, and a tokenless `POST /api/v1/ops/agents.tasks.list` answers `401` with the `resource_metadata` challenge. Without one the route answers `404` `NOT_FOUND` and the challenge is bare `Bearer`. |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-IDENTITY-R019.9` | ARBORA-IDENTITY-R019.9 (a body without an approval id answers 400). | ARBORA-IDENTITY-R019.9 (a list that cannot be read carries the note approval_source_unavailable). | ARBORA-IDENTITY-R019.9 (one decision wins on the revision). | n/a: a route makes one decision call | ARBORA-IDENTITY-R019.9 (a retry with the same key is one decision). | ARBORA-IDENTITY-R019.9 (an expired item answers 409). | ARBORA-IDENTITY-R019.9 (the route decides as the caller and never as the process). | n/a: nothing is stored |
| `ARBORA-IDENTITY-R653` | n/a: any exception is accepted | n/a: no dependency | n/a: a pure function | n/a: nothing is written | ARBORA-IDENTITY-R653 (a second installation changes nothing) | n/a: no wait | ARBORA-IDENTITY-R653 (a word that is no error code is redacted) | n/a: no stored data |
| `ARBORA-IDENTITY-R019.8` | ARBORA-IDENTITY-R019.8 (an approval of another action does not count). | ARBORA-IDENTITY-R019.8 (a hold that cannot be filed fails closed). | ARBORA-IDENTITY-R019.8 (one of two racing callers uses the approval). | ARBORA-IDENTITY-R019.8 (an item whose record is missing never counts). | ARBORA-IDENTITY-R019.8 (the same held action uses its open item again). | ARBORA-IDENTITY-R019.8 (an approval ends 24 hours after filing). | ARBORA-IDENTITY-R019.8 (only a person in the approver group counts). | ARBORA-IDENTITY-R019.8 (an item without its record is asked for again). |
| `ARBORA-IDENTITY-R019.7` | ARBORA-IDENTITY-R019.7 (another plan digest refuses PLAN_MISMATCH). | ARBORA-IDENTITY-R019.7 (an engine without the guard refuses). | ARBORA-IDENTITY-R019.7 (one decision wins on the revision). | n/a: a decision is one lease transition | ARBORA-IDENTITY-R019.7 (a repeated decision changes nothing). | ARBORA-IDENTITY-R019.7 (an expired item refuses PLAN_EXPIRED). | ARBORA-IDENTITY-R019.7 (a caller without the approver role gets NOT_FOUND). | ARBORA-IDENTITY-R019.7 (an item without its record is not verifiable and is asked for again). |
| `ARBORA-IDENTITY-R013.6` | n/a: the route takes no input | ARBORA-IDENTITY-R013.6 (an engine that does not answer adds nothing). | n/a: the answer is a read | n/a: one read | ARBORA-IDENTITY-R013.6 (the initialised answer is kept, any other is asked again). | ARBORA-IDENTITY-R013.6 (an engine that is slower than one second adds nothing). | ARBORA-IDENTITY-R013.6 (the answer holds exactly one more field). | n/a: a page that does not know the field ignores it |
| `ARBORA-IDENTITY-R013.7` | ARBORA-IDENTITY-R013.7 (the option and the typed directory id are needed). | ARBORA-IDENTITY-R013.7 (an audit chain that does not answer changes nothing). | ARBORA-IDENTITY-R013.7 (a run that stopped halfway is completed by the next one). | n/a: one person at a terminal | ARBORA-IDENTITY-R013.7 (nothing is held between runs). | n/a: one person per run | ARBORA-IDENTITY-R013.7 (no served operation, tool, agent or connector reaches it). | n/a: a new option |
| `ARBORA-IDENTITY-R013.8` | ARBORA-IDENTITY-R013.8 (an account of somebody else and a wider role refuse). | ARBORA-IDENTITY-R013.8 (an engine that refuses ends the run with its code). | ARBORA-IDENTITY-R013.8 (a run that stopped halfway is completed by the next one). | n/a: one run at a terminal | ARBORA-IDENTITY-R013.8 (a second run changes nothing). | n/a: one read at the start | ARBORA-IDENTITY-R013.8 (the entry holds one right and is in no group). | ARBORA-IDENTITY-R013.8 (a store claimed before gets the entry by its own command). |
| `ARBORA-IDENTITY-R012.2.3.3` | ARBORA-IDENTITY-R012.2.3.3 (an unknown provider and an answer to no request refuse). | ARBORA-IDENTITY-R012.2.3.2 (an engine that does not answer refuses). | ARBORA-IDENTITY-R012.2.3.3 (the engine gives a request out once). | n/a: the start writes one record | ARBORA-IDENTITY-R012.2.3.3 (a second answer to one request is refused). | ARBORA-IDENTITY-R012.2.3.3 (a request ends after 600 seconds). | ARBORA-IDENTITY-R012.2.3.3 (an answer in another browser is refused). | ARBORA-IDENTITY-R012.2.3.3 (an entry without `sso_url` is refused at the start of arbora). |
| `ARBORA-IDENTITY-R013.5` | n/a: the claims are made by the command and take no input | n/a: without the engine secret the command does not start | n/a: each run has its own claims | ARBORA-IDENTITY-R013.5 (a run that expires keeps the steps that are done). | n/a: a new run makes new claims | ARBORA-IDENTITY-R013.5 (a run ends after its time). | ARBORA-IDENTITY-R013.5 (the scopes of a run are exactly those its command needs). | n/a: nothing is stored |
| `ARBORA-IDENTITY-R013.4` | ARBORA-IDENTITY-R013.4 (an unknown provider or an unlinked subject changes nothing). | ARBORA-IDENTITY-R013.4 (an unreadable directory refuses DIRECTORY_UNREADABLE). | ARBORA-IDENTITY-R013.4 (a second approver in the group refuses APPROVER_EXISTS). | ARBORA-IDENTITY-R013.4 (link and group are read back, and a difference refuses NOT_ADDED). | ARBORA-IDENTITY-R013.4 (a run that stopped halfway is completed by the next one). | ARBORA-IDENTITY-R013.5 (a run ends after its time). | ARBORA-IDENTITY-R013.4 (only the host command reaches it). | ARBORA-IDENTITY-R013.4 (an upgraded store has no approver until this command runs). |
| `ARBORA-IDENTITY-R013.1` | ARBORA-IDENTITY-R013.1 (a subject provisioned to another principal refuses LINK_OWNERSHIP_CHANGES). | ARBORA-IDENTITY-R013.1 (an engine that does not answer ends the run). | ARBORA-IDENTITY-R013.1 (the engine admits one claim, and the second refuses CLAIM_ALREADY_DONE). | n/a: a claim is one engine call | ARBORA-IDENTITY-R013.1 (a second claim refuses CLAIM_ALREADY_DONE). | ARBORA-IDENTITY-R013.5 (a run ends after its time). | ARBORA-IDENTITY-R013.5 (the running process can not claim). | n/a: the store is claimed once in its life |
| `ARBORA-IDENTITY-R017.10` | ARBORA-IDENTITY-R017.10 (a malformed token names no connector) | ARBORA-IDENTITY-R017.10 (keys that cannot be read refuse) | n/a: the entries do not change while arbora runs | n/a: the row writes nothing | n/a: each token is checked alone | ARBORA-IDENTITY-R017.10 (a token of more than ten minutes is refused) | ARBORA-IDENTITY-R017.10 (the token opens no other route) | ARBORA-IDENTITY-R017.10 (without the file no connector has an identity) |
| `ARBORA-IDENTITY-R026.2` | ARBORA-IDENTITY-R026.2 (an unverified caller opens no session). | ARBORA-IDENTITY-R026.1 (the engine write needs the caller's own minted session). | ARBORA-IDENTITY-R026.2 (the node write is create-if-absent on the session id). | n/a: one node write, whole or none. | ARBORA-IDENTITY-R026.2 (a repeated initialize writes nothing new). | n/a: the hook reads no clock of its own. | ARBORA-IDENTITY-R026.2 (the write runs as the verified caller, never as the host). | n/a: a session node adds no persisted type. |
| `ARBORA-IDENTITY-R026.9` | ARBORA-IDENTITY-R026.9 (a subject the engine does not link is refused PRINCIPAL_UNKNOWN; an external store without the identity broker refuses the boot IDENTITY_BROKER_REQUIRED; a login while no process identity is bound is refused, never an internal error). | ARBORA-IDENTITY-R026.2 (the engine identity store it names). | ARBORA-IDENTITY-R026.9 (one broker call per token; the held id is guarded by a lock). | ARBORA-IDENTITY-R026.9 (a refused login holds nothing). | ARBORA-IDENTITY-R026.9 (the same token asks the broker once). | ARBORA-IDENTITY-R026.9 (the held id lapses with the token's expiry). | ARBORA-IDENTITY-R026.9 (each grant names one operation and one principal; the engine id, never the subject, is delegated). | n/a: a document. |
| `ARBORA-IDENTITY-R026.10` | ARBORA-IDENTITY-R026.10 (a wrong scope, tenant, audience or the process principal is refused at boot and after a renewal; incomplete client settings refuse the boot). | ARBORA-IDENTITY-R026.10 (the issuer is away at start or later: arbora serves, the readiness names it). | ARBORA-IDENTITY-R026.10 (twenty parallel logins make one request, also when it fails). | ARBORA-IDENTITY-R026.10 (a failed request keeps the held token only while it is valid). | ARBORA-IDENTITY-R026.10 (a held token is reused, not fetched again). | ARBORA-IDENTITY-R026.10 (an expired token is never used). | ARBORA-IDENTITY-R026.10 (no secret, reference or token in a log or an error). | ARBORA-IDENTITY-R026.10 (the pause between failed requests is bounded at 60 s). |
| `ARBORA-IDENTITY-R017.9` | ARBORA-IDENTITY-R017.9 (a malformed proof is no proof) | ARBORA-IDENTITY-R017.9 (an unreadable client secret proves nothing) | n/a: a set of own subjects behind a lock | n/a: the row writes nothing | ARBORA-IDENTITY-R017.9 (a proof can repeat until its end, only with the same token, method and path) | ARBORA-IDENTITY-R017.9 (a proof ends after 60 seconds) | ARBORA-IDENTITY-R017.9 (the own client at each door) | ARBORA-IDENTITY-R017.9 (an external caller that uses the client of arbora gets 401 after the upgrade and needs a client of its own) |
| `ARBORA-IDENTITY-R004.6` | ARBORA-IDENTITY-R004.6 (a confirmation of another preview is refused) | ARBORA-IDENTITY-R004.3 | ARBORA-IDENTITY-R004.6 (two confirmations of one preview run it once) | n/a: an effect is admitted whole or not at all | ARBORA-IDENTITY-R004.6 (the same confirmation runs nothing twice) | n/a: the present time limit of a preview holds | ARBORA-IDENTITY-R004.1 | n/a: no stored form changes |
| `ARBORA-IDENTITY-R019.10` | ARBORA-IDENTITY-R019.10 (a refused end or an unreadable cap widens nothing) | n/a: the rule is read from the policy | n/a: each decision reads the clock once | n/a: a rule matches or not | n/a: the row writes nothing | ARBORA-IDENTITY-R019.10 (the end) | ARBORA-IDENTITY-R019.10 (a rule that restricts never ends) | ARBORA-IDENTITY-R019.10 (a rule that lifts the cap without an end stops to apply, so an operator adds the end before the upgrade) |
| `ARBORA-IDENTITY-R004` | ARBORA-IDENTITY-R004 (a mode that is not known stops the start) | ARBORA-IDENTITY-R004 (a missing provider or account changes nothing) | n/a: covered by the children | n/a: covered by the children | n/a: covered by the children | n/a: the present limits hold | ARBORA-IDENTITY-R004 (only the local person acts in this mode) | ARBORA-IDENTITY-R004 (a store of a mode with sign-in is refused) |
| `ARBORA-IDENTITY-R004.1` | ARBORA-IDENTITY-R004.1 (a request without the local secret, or one that names another identity, is refused) | n/a: no provider is asked | n/a: the principal is a constant | n/a: nothing is written | n/a: the principal is a constant | n/a: the present limits hold | ARBORA-IDENTITY-R004.1 (an agent run and a network guest never get the rights of the local person) | ARBORA-IDENTITY-R004.1 (a new scope of the registry is held at once) |
| `ARBORA-IDENTITY-R004.2` | n/a: the answer has no input | n/a: no other system is asked | n/a: the mode is fixed while the process runs | n/a: a read | n/a: a read | n/a: a short text | ARBORA-IDENTITY-R004.2 (a client without the right to the doctor still sees the banner) | n/a: no stored form changes |
| `ARBORA-IDENTITY-R004.3` | ARBORA-IDENTITY-R004.3 (another sentence, an empty list of names or `*` stops the start) | ARBORA-IDENTITY-R004.3 (an engine of another mode stops the start) | ARBORA-IDENTITY-R004.3 (the mode can not change in a running process) | n/a: the check runs before the service listens | n/a: the check has no effect | ARBORA-IDENTITY-R004.3 (the list of names has a longest length) | ARBORA-IDENTITY-R004.3 (a foreign Host or Origin is refused) | ARBORA-IDENTITY-R004.3 (a store of a mode with sign-in is refused) |
| `ARBORA-IDENTITY-R030.3.1` | n/a: the route takes no input | ARBORA-IDENTITY-R030.3.1 | n/a: a static document | n/a: one response | n/a: a cacheable read | n/a: one small document | ARBORA-IDENTITY-R030.3.1 | ARBORA-IDENTITY-R030.3.1 |
| `ARBORA-IDENTITY-R006.2.1` | ARBORA-IDENTITY-R006.2.1 (a bad code or missing proof reaches no engine) | n/a: the engine mfa operations are a released dependency | n/a: the engine serializes the counter | n/a: the engine records the ceremony | ARBORA-IDENTITY-R006.2.1 (a replayed code refuses MFA_CODE_REPLAYED) | ARBORA-IDENTITY-R006.2.1 (lockout refuses MFA_LOCKED) | ARBORA-IDENTITY-R006.2.1 (no session answers 401) | n/a: no migration |
| `ARBORA-IDENTITY-R654` | ARBORA-IDENTITY-R654 (an ownership operation is not offered) | ARBORA-IDENTITY-R654 (the engine decides the scope) | n/a: the operations are not offered until the rewrite | n/a: nothing is written | n/a: a refusal repeats without effect | n/a: the refusal has no deadline of its own | ARBORA-IDENTITY-R654 (`identity:admin` decides the change) | ARBORA-IDENTITY-R654 (the rewrite replaces the refusal) |
| `ARBORA-IDENTITY-R005.2` | ARBORA-IDENTITY-R005.2 (a weak password refuses PASSWORD_POLICY_FAILED) | ARBORA-IDENTITY-R005.1 (the engine holds the accounts) | n/a: the engine serializes ceremonies per account | ARBORA-IDENTITY-R005.2 (a failed mutation proof changes nothing) | ARBORA-IDENTITY-R005.2 (a reset token is single use) | ARBORA-IDENTITY-R005.2 (login throttling is the engine's durable backoff) | ARBORA-IDENTITY-R005.2 (password change needs the signed-in session) | n/a: no state migrates |
| `ARBORA-IDENTITY-R056` | ARBORA-IDENTITY-R056 (a setting that can not be read) | ARBORA-IDENTITY-R056 (a refusal before the first write) | n/a: the installation starts one run | ARBORA-IDENTITY-R056 (an interrupted run is run again) | ARBORA-IDENTITY-R056 (a second run changes nothing) | n/a: a fixed number of records | ARBORA-IDENTITY-R056 (a privileged role needs its own setting) | ARBORA-IDENTITY-R056 (`--accept-change`) |
| `ARBORA-IDENTITY-R050` | n/a: the row takes no input | ARBORA-IDENTITY-R050 (a refused operation without a named reason fails the test) | n/a: a pure function | n/a: nothing to restore | n/a: a pure function | n/a: no wait | ARBORA-IDENTITY-R050 (no role holds an approver or service-only right) | n/a: arbora stores nothing |
| `ARBORA-IDENTITY-R054` | ARBORA-IDENTITY-R054 (an unknown and an ambiguous name) | ARBORA-IDENTITY-R054 (a refusal changes nothing) | n/a: one status write in the engine | ARBORA-IDENTITY-R054 (`enable` undoes `disable`) | n/a: a second run writes the same status | n/a: the command's own limit | ARBORA-IDENTITY-R054 (the emergency account stays) | n/a: arbora stores nothing |
| `ARBORA-IDENTITY-R055` | ARBORA-IDENTITY-R055 (a damaged record) | ARBORA-IDENTITY-R055 (a record that can not be written changes nothing) | ARBORA-IDENTITY-R055 (two writers at once) | ARBORA-IDENTITY-R055 (a new sign-in works at once) | ARBORA-IDENTITY-R055 (a time never moves back) | n/a: one small record for each person | ARBORA-IDENTITY-R055 (only arbora's process reads and writes it) | n/a: without the record every token counts until it ends |
| `ARBORA-IDENTITY-R652` | ARBORA-IDENTITY-R652 (apply without an approval reference is refused) | ARBORA-IDENTITY-R654 (the engine's ownership fact decides the rewrite) | n/a: the engine applies one batch | ARBORA-IDENTITY-R652 (a plan digest that changed refuses the apply) | ARBORA-IDENTITY-R652 (the same plan replays to the same result) | n/a: the engine bounds the batch | ARBORA-IDENTITY-R652 (apply needs an approval) | ARBORA-IDENTITY-R654 (the operations are rewritten against the registry fact) |
| `ARBORA-IDENTITY-R660.1` | n/a: the pipeline refuses invalid input first | ARBORA-IDENTITY-R019.8 | ARBORA-IDENTITY-R019.8 | ARBORA-IDENTITY-R019.8 | ARBORA-IDENTITY-R019.8 | ARBORA-IDENTITY-R019.8 | n/a: the filing rides the caller's verified session | n/a: the row adds no stored shape |
| `ARBORA-IDENTITY-R660.2` | n/a: the pipeline refuses invalid input first | ARBORA-IDENTITY-R660.1 | n/a: one decision per approval id | n/a: dispatch starts only after the probe | n/a: a retry re-probes the same lease | ARBORA-IDENTITY-R019.8 | n/a: the consumed lease is the authority | n/a: the row adds no stored shape |
| `ARBORA-IDENTITY-R660.3` | n/a: the pipeline refuses invalid input first | ARBORA-IDENTITY-R660.2 | n/a: one handler serves every door | ARBORA-IDENTITY-R660.1 | n/a: a retry re-enters the one handler | n/a: the row sets no timer | n/a: the doors already authenticate the caller | n/a: the row adds no stored shape |
| `ARBORA-IDENTITY-R660.4` | n/a: the test drives valid calls only | ARBORA-IDENTITY-R660.3 | n/a: the count is per dispatch | n/a: the row changes no production code | n/a: the test reruns clean | n/a: the row sets no timer | n/a: the row adds no authority surface | n/a: the test-only row |
| `ARBORA-IDENTITY-R034` | ARBORA-IDENTITY-R034 (another list digest refuses IDENTITY_OWNER_LIST_CHANGED) | n/a: an engine that does not answer fails the call as every identity operation | ARBORA-IDENTITY-R034 (the second of two answers refuses IDENTITY_OWNER_CHOICE_ANSWERED) | n/a: the engine writes one commit | ARBORA-IDENTITY-R034 (a repeat refuses and changes nothing) | ARBORA-IDENTITY-R034 (a second factor older than 300 seconds refuses) | ARBORA-IDENTITY-R034 (an agent, a service and a delegated token are refused) | n/a: arbora stores nothing |
| `ARBORA-IDENTITY-R035` | ARBORA-IDENTITY-R035 (an unknown person refuses as today) | n/a: an engine that does not answer fails the call as every identity operation | ARBORA-IDENTITY-R035 (the engine compares the members again when the action runs) | ARBORA-IDENTITY-R035 (each person is one request, and one refusal leaves the others) | ARBORA-IDENTITY-R035 (a repeat finds the same requests) | n/a: a request waits 7 days as its kind says | ARBORA-IDENTITY-R035 (an administrator alone changes no approver group) | n/a: arbora stores nothing |
| `ARBORA-IDENTITY-R036` | n/a: the row takes no input | ARBORA-IDENTITY-R036 (no channel leaves the sign-in notice) | ARBORA-IDENTITY-R036 (two hosts send with one idempotency key, the audit id) | ARBORA-IDENTITY-R036 (a channel that fails is tried again at the next tick) | ARBORA-IDENTITY-R036 (the key keeps a channel from getting it twice) | ARBORA-IDENTITY-R036 (each send ends after 10 seconds) | n/a: the message names no person | n/a: arbora stores nothing |
| `ARBORA-IDENTITY-R660.5` | ARBORA-IDENTITY-R660.5 (a relaxing rule refuses COMPUTER_USE_TIER_INVALID) | ARBORA-IDENTITY-R660.5 (a missing class counts as approval_required) | ARBORA-IDENTITY-R660.5 (the class is fixed for the life of a session) | ARBORA-IDENTITY-R660.2 | ARBORA-IDENTITY-R660.2 | n/a: the rule sets no timer | ARBORA-IDENTITY-R660.5 (the caller cannot name its own class) | ARBORA-IDENTITY-R660.5 (an older rule file with one rule loads as approval_required for every class) |
| `ARBORA-IDENTITY-R660.6` | ARBORA-IDENTITY-R660.6 (a changed field changes the digest and refuses APPROVAL_REQUIRED) | ARBORA-IDENTITY-R660.6 (an unavailable approval store refuses and opens nothing) | ARBORA-IDENTITY-R660.6 (one approval opens one session) | ARBORA-IDENTITY-R660.6 (an approved open that the person refuses uses up the approval) | ARBORA-IDENTITY-R660.6 (a retry needs a new approval) | ARBORA-IDENTITY-R660.6 (an unused approval ends with its lease) | ARBORA-IDENTITY-R660.6 (an agent that approves itself refuses SELF_APPROVAL_REFUSED) | n/a: the kind is new |
| `ARBORA-IDENTITY-R013.7` | ARBORA-IDENTITY-R013.7 (an unknown approver or an inactive person is refused) | ARBORA-IDENTITY-R013.7 (an engine that does not answer ends the run and says which step is done) | ARBORA-IDENTITY-R013.7 (two runs at once leave one member) | ARBORA-IDENTITY-R013.7 (the new member is added before the old one goes, so the group is never empty) | ARBORA-IDENTITY-R013.7 (a repeated run completes the open steps only) | n/a: one person for each run | ARBORA-IDENTITY-R013.7 (a call through the served door does not exist) | n/a: no stored format changes |
| `ARBORA-IDENTITY-R018.3` | ARBORA-IDENTITY-R018.3 (an unknown user refuses USER_NOT_FOUND) | ARBORA-IDENTITY-R018.3 (an answer of another kind is UNAVAILABLE) | n/a: the engine serializes identity changes | n/a: each operation is one engine request | ARBORA-IDENTITY-R018.3 (a taken username refuses USER_EXISTS) | ARBORA-IDENTITY-R018.3 (a list holds the keys of one principal only) | ARBORA-IDENTITY-R018.3 (own keys are read for the verified caller and rows of another principal are dropped) | n/a: arbora persists no identity record |
| `ARBORA-IDENTITY-R013.10` | ARBORA-IDENTITY-R013.10 (an unknown approver or an inactive person is refused) | ARBORA-IDENTITY-R013.10 (an engine that does not answer ends the run and says which step is done) | ARBORA-IDENTITY-R013.10 (two runs at once leave one member) | ARBORA-IDENTITY-R013.10 (the new member is added before the old one goes, so the group is never empty) | ARBORA-IDENTITY-R013.10 (a repeated run completes the open steps only) | n/a: one person for each run | ARBORA-IDENTITY-R013.10 (a call through the served door does not exist) | n/a: no stored format changes |
| `ARBORA-IDENTITY-R651` | ARBORA-IDENTITY-R651 (the engine refuses INVALID_ARGUMENT) | n/a: an engine that does not answer is the common refusal of the engine call | n/a: the engine orders the writes of a node | n/a: one engine call | n/a: a repeated grant or revoke leaves the same share | n/a: the limit of the engine call applies | ARBORA-IDENTITY-R651 (the engine refuses ACCESS_DENIED for a caller who may not share the node) | n/a: no state migrates |
| `ARBORA-IDENTITY-R014.1` | ARBORA-IDENTITY-R014.1 (an unknown mode fails validation) | ARBORA-IDENTITY-R014.1 (a code of the engine passes unchanged) | ARBORA-IDENTITY-R014.1 (a stale epoch is refused) | n/a: the engine changes the mode in one commit | ARBORA-IDENTITY-R014.1 (a repeat at the old epoch is refused) | n/a: one engine call with the limit of the pipeline | ARBORA-IDENTITY-R014.1 (a person confirms it at the console) | ARBORA-IDENTITY-R014.1 (the engine keeps the mode) |

## Row test entries

- `ARBORA-IDENTITY-R654`: `tests/api/test_pending_engine_scopes.py::test_an_operation_with_a_listed_scope_is_not_offered` (L2): the operations are not offered; the rewrite waits on it.
- `ARBORA-IDENTITY-R005.2`: `tests/identity/test_account_lifecycle_served.py::test_register_login_change_reset_logout` (L3): the proof refusal, the uniform 202 and 400 bodies, the policy refusal and an audit with no password or token.
- `ARBORA-IDENTITY-R056`: `tests/identity/test_installation.py` (L2) proves the Outcome.
- `ARBORA-IDENTITY-R050`: `tests/security/test_role_rights.py::test_the_administrator_is_refused_nothing_that_a_person_may_do` (L2) proves the Outcome.
- `ARBORA-IDENTITY-R054`: `tests/identity/test_host_people.py::test_a_disabled_person_is_refused_and_their_sessions_end` (L2) proves the Outcome.
- `ARBORA-IDENTITY-R055`: `tests/identity/test_token_cutoffs.py::test_a_lost_right_ends_the_earlier_tokens_first` (L2) proves the Outcome. `tests/identity/test_sessions_end_real_boot.py` (L5) proves it on a real engine, with a working run.
- `ARBORA-IDENTITY-R652`: `tests/api/test_access_ops.py::test_ownership_apply_requires_approval` (L3): apply requires approval over HTTP and MCP with a loopback engine.

## Row test entries

- `ARBORA-IDENTITY-R660.1`: `tests/access/test_computer_use_approvals.py::test_a_held_target_action_files_one_control_lease` (planned): the hold files one `action.approval` lease, files no graph node, and the grant carries the target session, the tool and the request digest.
- `ARBORA-IDENTITY-R660.2`: `tests/access/test_computer_use_approvals.py::test_only_a_consumed_unexpired_same_digest_lease_authorizes_dispatch` (planned): without the lease the call refuses `APPROVAL_REQUIRED` before target contact; with the lease the forwarded call carries the approval record.
- `ARBORA-IDENTITY-R660.3`: `tests/access/test_computer_use_approvals.py::test_every_door_reaches_the_gate_through_one_handler` (planned): each door drives the same handler and the same gate probe.
- `ARBORA-IDENTITY-R660.4`: `tests/access/test_computer_use_approvals.py::test_the_gate_probes_the_lease_store_once_per_dispatch` (planned): the count is one approval probe per dispatch and zero probes on an observation call.
- `ARBORA-IDENTITY-R034`: `tests/identity/test_owner_approver_choice_served.py::test_the_first_owner_answers_once_for_all_approver_groups` (new: `tests/identity/test_owner_approver_choice_served.py`) (L3, planned) proves the Outcome.
  - Tests: `tests/identity/test_owner_approver_choice_served.py::test_the_first_owner_answers_once_for_all_approver_groups`
  - Fixture: a loopback engine with a claimed store, the one person `owner`, a second-factor record of 60 seconds and an agent token.
  - Asserts: the first read is `unasked` and lists every approver group with a sentence; after `accept` the state is `accepted` and `identity.groups.list` shows `owner` in each group; on a second store `decline` leaves every approver group empty.
  - Negative: a second answer refuses IDENTITY_OWNER_CHOICE_ANSWERED; a second person in the store refuses IDENTITY_OWNER_NOT_SOLE; a session without a fresh second factor, also when the call claims one, refuses IDENTITY_OWNER_REAUTH_REQUIRED; an older digest refuses IDENTITY_OWNER_LIST_CHANGED; the agent token refuses SCOPE_DENIED.
- `ARBORA-IDENTITY-R035`: `tests/identity/test_approver_membership_door.py::test_an_approver_group_changes_after_one_approval_and_the_answer_names_the_request` (new: `tests/identity/test_approver_membership_door.py`) (L3, planned) proves the Outcome.
  - Tests: `tests/identity/test_approver_membership_door.py::test_an_approver_group_changes_after_one_approval_and_the_answer_names_the_request`
  - Fixture: a loopback engine with `alice` and `bob` in `access-approvers` and `release-approvers`, the administrator `carol`, and a group `readers` without an approver scope.
  - Asserts: `carol` removes `bob` from `release-approvers`: the answer holds one waiting request and `bob` is still a member; after `alice` approves he is not; a change of `readers` is done at once.
  - Negative: a member write that skips the request refuses IDENTITY_APPROVER_CHANGE_UNAPPROVED; the first member of an empty `access-approvers` without a second factor refuses REAUTH_REQUIRED; a caller without `identity:admin` refuses SCOPE_DENIED.
- `ARBORA-IDENTITY-R051`: `tests/access/test_own_right_real_engine.py::test_a_question_that_only_a_service_may_ask_is_answered_for_a_person` (L3) proves the Outcome. `::test_a_run_started_meanwhile_gets_the_rights_of_the_person_only` proves that no run receives one of the four rights.
  - Fixture: a real engine with one graph and two ordinary principals that may read it.
  - Asserts: the engine refuses the person's own `CheckAccess`; through the operation the same question is answered; the lease list and the capacity status answer.
  - Negative: a caller that may not read the graph and a graph that does not exist answer `allowed: false`.
- `ARBORA-IDENTITY-R036`: `tests/identity/test_approver_recovery_notice.py::test_a_recovery_is_reported_on_every_channel_until_delivered` (new: `tests/identity/test_approver_recovery_notice.py`) (L2, planned) proves the Outcome.
  - Tests: `tests/identity/test_approver_recovery_notice.py::test_a_recovery_is_reported_on_every_channel_until_delivered`
  - Fixture: an engine double with one open notice and two channels, one of which fails once.
  - Asserts: the first tick reaches the working channel, the second tick the other, each gets one message; the session read shows the notice until the wait ends.
  - Negative: with no channel the notice stays open and the sign-in shows it; the message holds no person id.
- `ARBORA-IDENTITY-R660.5`: Test: `tests/access/test_computer_use_approvals.py::test_the_target_class_decides_the_tier_and_no_rule_relaxes_it` (planned). It asserts that each class has its tier, an unknown class waits, a class in the call arguments changes nothing, and a relaxing rule refuses at load.
- `ARBORA-IDENTITY-R660.6`: Test: `tests/access/test_computer_use_approvals.py::test_a_session_open_needs_an_exact_approval_and_never_replaces_consent` (planned). It asserts that a changed scope or duration needs a new approval, an agent cannot approve itself, a standing authorization row for this operation refuses at load, and an approved open still asks for consent.
- `ARBORA-IDENTITY-R013.10`: planned L3 `tests/identity/test_recover_approver.py::test_a_locked_out_approver_is_replaced_on_the_host`.
- `ARBORA-IDENTITY-R013.7`: planned L3 `tests/identity/test_recover_approver.py::test_a_locked_out_approver_is_replaced_on_the_host`.
- `ARBORA-IDENTITY-R053`: `tests/security/test_caller_in_threads.py::test_a_helper_thread_keeps_the_caller` and `::test_a_person_without_the_right_is_refused_on_the_thread_too` (L1) prove the Outcome.
- `ARBORA-IDENTITY-R053.1`: planned L3, a person's work without a session is refused by a served host.
