# Delivery tasks — ARBORA-IDENTITY-ACCESS

State: READY FOR IMPLEMENTATION. Check a task only with an exact commit and test reference in `evidence.md`.

- **GIA-01 (IA-01/02):** Define engine identity/access DTOs, typed errors, scope classes and test fixture. Implement durable mode read/CAS and local issuer key-store adapter. Prove IT-01.
- **GIA-02 (IA-03/14):** Add identity ports and one serving composition root. Route `none` bootstrap requests through the normal signed engine session. Enforce bind/Host/Origin policy and warning surfaces. Prove IT-02 and IT-13.
- **GIA-03 (IA-04):** Implement local account and session ceremonies with hashed server-side IDs, CSRF, rate limits, rotation, revocation and uniform errors. Prove IT-03.
- **GIA-04 (IA-05):** Add TOTP, WebAuthn, recovery-code and group-MFA policies while preserving action step-up. Prove IT-04.
- **GIA-05 (IA-06/07):** Build identity self/admin operations and service/API key path; wire REST/MCP/CLI to the same authority. Refuse to advertise unavailable engine-backed methods. Prove IT-05/06.
- **GIA-06 (IA-12/13):** Build access request, approval, lease, check and explanation service with exact-scope registry and fail-closed fleet/unknown-tool checks. Prove IT-11/12.
  - Partial (ARBORA-IDENTITY-R019): `arbora.access.service`/`arbora.api.ops.access` registers `access.elevation.request/list/revoke/approve`, `access.leases.list/get`, `access.check` and `access.explain_policy` against the installed EG scope contract. `approvals.list/get/grant/deny` are implemented in the same service module but not yet registered as operations: the installed EG contract does not publish `approvals:read`/`approvals:decide` scopes. Follow-up: register those four operations once EG adds the two scopes.
- **GIA-07 (IA-08/09/15):** Add mockable OIDC, LDAP, SCIM, brokered SAML and optional SMTP adapters with strict validation, source-tagged memberships and deprovisioning. Prove IT-07/08/09.
- **GIA-08 (IA-10):** Add `arbora identity` commands, configuration defaults, doctor diagnostics and public operator guidance within this repository's GitHub Pages source. Prove CLI portions of IT-09.
- **GIA-09 (IA-11):** Create and run the three-mode decision table and owned-data transition round trip. Use it across the engine and Arbora contract fixture. Prove IT-10.
- **GIA-09A (IA-16):** Inventory every Arbora engine client, carry a verified local-issuer or permitted service token through each one, prove allow/deny and no fallback with IT-14, then coordinate removal of the engine authentication opt-out. Record the exact engine and Arbora commits separately.
- **GIA-10:** Run all portable tests on the exact candidate commit; run Ruff, Mypy, hooks, CCCC, KISS, Dupehound, jscpd, frozen lock and wheel checks. Fix findings without weakening thresholds; record each job in `evidence.md`.
- **GIA-11:** Merge the reviewed implementation to default branch; record exact commit and re-run acceptance evidence against that commit. Update delivery and acceptance states individually.

## Rapid-delivery split (2026-10-09)

- [x] T001 ARBORA-IDENTITY-R004 GIA-RD-01: Split , `R006`, `R007` into `.1` (typed model +
- [x] T002 ARBORA-IDENTITY-R008 GIA-RD-02: Split , `R009`, `R010` into `.1` (typed model +
- [x] T003 ARBORA-IDENTITY-R011 GIA-RD-03: Split , `R012` into `.1` (typed model +
  validation + refusal tests under `arbora/identity/`) and `.2` (remaining behavior,
  stays `SPECIFIED`). Parents are now rollups. See `requirements.md`/`status.json`.

## Source ID coverage

`ARBORA-IDENTITY-R001`, `ARBORA-IDENTITY-R002`–`ARBORA-IDENTITY-R017`, `ARBORA-IDENTITY-R018`, `ARBORA-IDENTITY-R019`, `ARBORA-IDENTITY-R020`, `ARBORA-IDENTITY-R021`, `ARBORA-IDENTITY-R022`, and `ARBORA-IDENTITY-R023` map to IA requirements in `spec.md`. Source IDs identify intended work, not completion. Cross-repository owners implement their side of the contract stated in this spec. Arbora tasks cannot close their delivery without their own accepted evidence.

## Strict producer follow-through

- Qualify EG credential-derived context and authoritative source expiry;
  reject bare lookup and missing generated capability.
- Inject existing verified broker and secret-backed issuer, preserving the
  strict prepared claims and exact scope ceiling without local grants.
- Qualify EG session reference/expiry/pending/MFA response and atomic rotation.
- Implement the existing WebUI evidence port with request-local private
  bindings, after-await rechecks and exact C caller-session-instance pairing.
- Prove cleanup, cancellation, refresh and concurrent request isolation at
  the mounted E/C integration boundary before claiming browser availability.

## Decomposition children (tracked)

- **ARBORA-IDENTITY-R004.1:** One local person with all rights
- **ARBORA-IDENTITY-R004.2:** Bootstrap resolution path, Host/Origin validation, unsecured-mode indicators
- **ARBORA-IDENTITY-R006:** Optional MFA with TOTP, WebAuthn, and recovery codes (rollup)
- **ARBORA-IDENTITY-R006.1:** Typed MFA enrollment model with refusal tests
- **ARBORA-IDENTITY-R006.2:** TOTP, WebAuthn, recovery-code ceremonies and group enforcement
- **ARBORA-IDENTITY-R007:** Admin console tabs with mapping dry-run and mode wizard (rollup)
- **ARBORA-IDENTITY-R007.1:** Typed admin-console tab model with refusal tests
- **ARBORA-IDENTITY-R007.2:** Mapping dry-run preview and mode-transition wizard
- **ARBORA-IDENTITY-R008.1:** Typed API-key grant model with refusal tests
- **ARBORA-IDENTITY-R008.2:** Scope intersection at use time and immediate revocation
- **ARBORA-IDENTITY-R009:** Multi-provider OIDC with mapping rules and JIT policy
- **ARBORA-IDENTITY-R009.1:** Typed OIDC mapping-rule model with refusal tests
- **ARBORA-IDENTITY-R009.2:** OIDC authentication flow (rollup)
- **ARBORA-IDENTITY-R009.2.1:** Ordered claim-to-rule evaluation
- **ARBORA-IDENTITY-R009.2.2:** ID-token validation inputs and typed refusal
- **ARBORA-IDENTITY-R009.2.3:** Callback handler wiring, link migration, hinted logout
- **ARBORA-IDENTITY-R009.2.4:** Live IdP probe
- **ARBORA-IDENTITY-R010:** LDAPS bind with nested group sync
- **ARBORA-IDENTITY-R010.1:** Typed LDAPS bind-config model with refusal tests
- **ARBORA-IDENTITY-R010.2:** Directory bind, filter escaping, nested-group sync, deprovisioning (rollup)
- **ARBORA-IDENTITY-R010.2.1:** Group-DN-to-role mapping evaluation with refusal on no match
- **ARBORA-IDENTITY-R010.2.2:** Bind through injected directory port, filter escaping
- **ARBORA-IDENTITY-R010.2.3:** Scheduled nested-group sync and deprovisioning (rollup)
- **ARBORA-IDENTITY-R010.2.3.1:** Pure directory sync plan with empty-snapshot refusal
- **ARBORA-IDENTITY-R010.2.3.2:** Schedule the sync and apply the plan through the identity port
- **ARBORA-IDENTITY-R010.2.4:** Live directory probe
- **ARBORA-IDENTITY-R011.1:** Typed SCIM service-credential model with refusal tests
- **ARBORA-IDENTITY-R011.2:** SCIM create/update/patch/deactivate server surface (rollup)
- **ARBORA-IDENTITY-R011.2.1:** Typed SCIM User resource model with refusal tests
- **ARBORA-IDENTITY-R011.2.2:** SCIM credential check via `ScimServiceCredential.authorizes`
- **ARBORA-IDENTITY-R011.2.3:** SCIM create/patch/deactivate handlers through an injected identity port
- **ARBORA-IDENTITY-R011.2.4:** SCIM route registration
- **ARBORA-IDENTITY-R012:** Native SAML service provider (rollup)
- **ARBORA-IDENTITY-R012.1:** Typed SAML service-provider model with refusal tests
- **ARBORA-IDENTITY-R012.2:** Assertion verification and SAML sign-in (rollup)
- **ARBORA-IDENTITY-R012.2.1:** Typed parsed-assertion model and audience/recipient/time-window checks
- **ARBORA-IDENTITY-R012.2.2:** Signature verification through an injected verifier port
- **ARBORA-IDENTITY-R012.2.3:** Replay check and sign-in handler wiring
- **ARBORA-IDENTITY-R012.2.3.1:** Replay check through a seen-assertion-id store port
- **ARBORA-IDENTITY-R012.2.3.2:** Sign-in handler wiring into the browser authority
- **ARBORA-IDENTITY-R012.2.4:** Live IdP sign-in probe
- **ARBORA-IDENTITY-R012.2.5:** SAML response reader over a maintained signature library
- **ARBORA-IDENTITY-R016:** Optional SMTP adapter for identity email
- **ARBORA-IDENTITY-R016.1:** Remaining scope of ARBORA-IDENTITY-R016 (slice .1): Optional SMTP adapter for identity email
- **ARBORA-IDENTITY-R016.2:** Remaining scope of ARBORA-IDENTITY-R016 (slice .2): Optional SMTP adapter for identity email
- **ARBORA-IDENTITY-R017.1:** Remaining scope of ARBORA-IDENTITY-R017 (slice .1): Remove the unauthenticated opt-out once clients migrate
- **ARBORA-IDENTITY-R017.2:** Remaining scope of ARBORA-IDENTITY-R017 (slice .2): Remove the unauthenticated opt-out once clients migrate
- **ARBORA-IDENTITY-R004.2:** Bootstrap resolution path, Host/Origin validation, unsecured-mode indicators
- **ARBORA-IDENTITY-R006:** Optional MFA with TOTP, WebAuthn, and recovery codes (rollup)
- **ARBORA-IDENTITY-R006.1:** Typed MFA enrollment model with refusal tests
- **ARBORA-IDENTITY-R006.2:** TOTP, WebAuthn, recovery-code ceremonies and group enforcement
- **ARBORA-IDENTITY-R007:** Admin console tabs with mapping dry-run and mode wizard (rollup)
- **ARBORA-IDENTITY-R007.1:** Typed admin-console tab model with refusal tests
- **ARBORA-IDENTITY-R007.2:** Mapping dry-run preview and mode-transition wizard
- **ARBORA-IDENTITY-R025:** Register identity ops once the engine contract lists `identity:admin`.
- **ARBORA-IDENTITY-R026:** Hosted sessions are attributed to a client and segmented by principal (rollup).
- **ARBORA-IDENTITY-R026.1:** Client session record.
- **ARBORA-IDENTITY-R026.2:** Record at session open.
- **ARBORA-IDENTITY-R026.3:** Runs carry the session id.
- **ARBORA-IDENTITY-R026.4:** Audit event per run.
- **ARBORA-IDENTITY-R026.5:** Caller-scoped client listing.
- **ARBORA-IDENTITY-R026.6:** User and service account parity.
- **ARBORA-IDENTITY-R026.7:** Cross-client denial is uniform.

- **ARBORA-IDENTITY-R023.1:** Model: scoped identity synthesis.
- **ARBORA-IDENTITY-R023.2:** Behavior: scoped identity synthesis.
- **ARBORA-IDENTITY-R023.3:** Wiring: scoped identity synthesis.
- **ARBORA-IDENTITY-R023.4:** Refusal: scoped identity synthesis.
- **ARBORA-IDENTITY-R023.5:** Evidence: scoped identity synthesis.
- **ARBORA-IDENTITY-R023.6:** Hot-path proof: scoped identity synthesis.
- **ARBORA-IDENTITY-R017.3:** Model: scoped identity synthesis.
- **ARBORA-IDENTITY-R017.4:** Behavior: scoped identity synthesis.
- **ARBORA-IDENTITY-R017.5:** Wiring: scoped identity synthesis.
- **ARBORA-IDENTITY-R017.6:** Refusal: scoped identity synthesis.
- **ARBORA-IDENTITY-R017.7:** Evidence: scoped identity synthesis.
- **ARBORA-IDENTITY-R017.8:** Hot-path proof: scoped identity synthesis.
- **ARBORA-IDENTITY-R019.1:** Model: scoped identity synthesis.
- **ARBORA-IDENTITY-R019.2:** Behavior: scoped identity synthesis.
- **ARBORA-IDENTITY-R019.3:** Wiring: scoped identity synthesis.
- **ARBORA-IDENTITY-R019.4:** Refusal: scoped identity synthesis.
- **ARBORA-IDENTITY-R019.5:** Evidence: scoped identity synthesis.
- **ARBORA-IDENTITY-R019.6:** Hot-path proof: scoped identity synthesis.

## Additional owner requirements

- [ ] T004 ARBORA-IDENTITY-R026.8 Deliver every requirement in requirements.md.
- [x] T005 ARBORA-IDENTITY-R002.1 scope registry read from the engine's run-time method catalog scopes. Evidence: `tests/security/test_scope_registry.py::test_the_registry_is_the_installed_engine_catalog_scopes`.
- [x] T006 ARBORA-IDENTITY-R027 Process authority renews indefinitely; failures log their cause and readiness names the reason. Evidence: `tests/mcp_server/test_process_authority_renewal.py`.
- [x] T007 ARBORA-IDENTITY-R029 A run renews its caller's authority while active, bounded and audited; stops on end, cancel or revocation; fan-out inherits. Evidence: `tests/mcp_server/test_caller_run_authority.py`.
- [ ] T008 ARBORA-IDENTITY-R029.4 Issued bearers carry the opaque session-reference claim.
- [ ] T009 ARBORA-IDENTITY-R029.5 Logout and session-revocation routes call `revoke_caller`.
- [ ] T010 ARBORA-IDENTITY-R029.6 The renewal loop registers an engine-backed check via `CALLER_REVOCATIONS.add_check` using `MEDULLA-TYPED-PACKS-R085.3`.

## Delegated identity for connector calls (R028)

- [ ] T011 ARBORA-IDENTITY-R028 Connector calls that need a user identity carry a delegated identity (rollup).
- [ ] T012 ARBORA-IDENTITY-R028.1 Model.
- [ ] T013 ARBORA-IDENTITY-R028.2 Behavior.
- [ ] T014 ARBORA-IDENTITY-R028.3 Wiring.
- [ ] T015 ARBORA-IDENTITY-R028.4 Refusal.
- [ ] T016 ARBORA-IDENTITY-R028.5 Evidence.
- [ ] T017 ARBORA-IDENTITY-R028.6 Hot-path proof.

## WebUI mode composition extension

- ARBORA-IDENTITY-R004.7: qualify explicit mode configuration with installed WebUI in none, EG and external OIDC modes. Source mode tests are not release qualification.
- ARBORA-IDENTITY-R004.4: qualify host admission middleware with a configured issuer/auth route owner, current EG session checks, renewal and WebSocket support. Current HTTP adapter deliberately refuses unsupported cookie WebSocket admission.
- ARBORA-IDENTITY-R004.5: finish and qualify same-owner HTTP dispatch composition. Source tests cover the bounded non-streaming fence; installed WebUI integration and real effect boundaries remain open. Keep browser streaming unavailable until a task-safe lifetime contract is qualified.
- ARBORA-IDENTITY-R004.6: serve each write with a preview and one confirmation of the local person, and remove the policy list.

## Source-only delivery and open integration children

- ARBORA-IDENTITY-R004.7.1: Host mode configuration source contract. Source tests exercise typed settings, factory arguments and refusal with an older incompatible WebUI factory.
- ARBORA-IDENTITY-R004.7.2: Installed identity-mode startup. Installed package startup, provider failure and mode-change probes remain required.
- ARBORA-IDENTITY-R004.4.1: Bound HTTP adapter source contract. Source fixtures prove routing, cleanup, redaction and refusal; they do not prove deployed login.
- ARBORA-IDENTITY-R004.4.2: Installed browser identity lifecycle. Real issuer/session and browser lifecycle probes remain required.
- ARBORA-IDENTITY-R004.5.1: Private same-owner dispatch source contract. Synthetic-owner tests prove bounded non-streaming dispatch, mounted routing, races and cancellation without claiming native effects.
- ARBORA-IDENTITY-R004.5.2: Canonical WebUI factory safety source contract. Factory source tests use synthetic issuer/runtime facts and one shared-pipeline read. Cover malformed bodies, redaction, rate and capacity refusal.
- ARBORA-IDENTITY-R004.5.3: Installed and native dispatch qualification. Real effect-boundary, installed provider and streaming qualification remain open.

### Explicit anonymous local mode amendment

- Add explicit process-selected mode, separate anonymous caller/session provenance, and unsigned EG client composition.
- Preserve verified carrier rejection, human/service rules, approval scopes, and authenticated-default behavior.
- Add focused mode/provenance/ASGI/transport tests, including malformed identity and nonlocal/credential request refusals.
- Validate real native EG persistence, effect journaling, real served Arbora and actual TUI with only the model simulated.
- Validate separate fresh authenticated stack and missing-token refusal after anonymous acceptance.
- Complete independent review and upstream CI before merge.

- [ ] T018 ARBORA-IDENTITY-R004.8 Complete all anonymous task access children.
- [x] T019 ARBORA-IDENTITY-R004.8.1 Implement and test the served read contract with synthetic native evidence.
- [ ] T020 ARBORA-IDENTITY-R004.8.2 Reconcile native anonymous ownership and qualify installed reads before activation.
- [x] T021 ARBORA-IDENTITY-R004.8.3 Qualify the existing public native client adapter with synthetic transport tests.


- [ ] T022 ARBORA-IDENTITY-R004.9 Complete the local anonymous text execution children.
- [x] T023 ARBORA-IDENTITY-R004.9.1 Compose native admission and the received text-only harness in source tests.
- [ ] T024 ARBORA-IDENTITY-R004.9.2 Qualify installed local sends and cancellation before activation.
- [ ] T025 ARBORA-IDENTITY-R004.9.3 Qualify owner-bound durable answer recovery.

- [x] T026 ARBORA-IDENTITY-R004.9.3.1 Test bounded native event storage and committed-reference recovery in source composition.
- [ ] T027 ARBORA-IDENTITY-R004.9.3.2 Qualify installed host and native restart recovery.
- [ ] T028 ARBORA-IDENTITY-R001 Elevation request, approve and revoke operations on every surface.
- [ ] T029 ARBORA-IDENTITY-R002 Domain scopes consume the generated scope registry.
- [x] T030 ARBORA-IDENTITY-R002.2 The scope registry is ingested from the handshake.
- [ ] T031 ARBORA-IDENTITY-R003 Persistent local token issuer with secret-backed key.
- [ ] T032 ARBORA-IDENTITY-R004.1 The local person with all rights.
- [ ] T033 ARBORA-IDENTITY-R004.2 Unsecured-mode indicators.
- [ ] T034 ARBORA-IDENTITY-R004.3 Explicit tokenless local mode.
- [ ] T035 ARBORA-IDENTITY-R005 Local account lifecycle with server-side sessions (rollup).
- [ ] T036 ARBORA-IDENTITY-R005.1 Consume exact persisted session facts.
- [ ] T037 ARBORA-IDENTITY-R005.2 Account ceremonies and throttling.
- [ ] T038 ARBORA-IDENTITY-R006 Optional MFA with TOTP, WebAuthn and recovery codes (rollup).
- [x] T039 ARBORA-IDENTITY-R006.1 Typed MFA enrollment model.
- [ ] T040 ARBORA-IDENTITY-R006.2 MFA ceremonies.
- [ ] T041 ARBORA-IDENTITY-R007 Admin console tabs with mapping dry-run and mode wizard (rollup).
- [x] T042 ARBORA-IDENTITY-R007.1 Typed admin-console tab model.
- [ ] T043 ARBORA-IDENTITY-R007.2 Mapping dry-run and mode-transition behaviour.
- [ ] T044 ARBORA-IDENTITY-R009 Multi-provider OIDC with mapping rules and JIT policy (rollup).
- [ ] T045 ARBORA-IDENTITY-R010 LDAPS bind with nested group sync (rollup).
- [x] T046 ARBORA-IDENTITY-R008.1 Typed API-key grant model.
- [x] T047 ARBORA-IDENTITY-R008.2 Scope intersection and revocation.
- [x] T048 ARBORA-IDENTITY-R009.1 RETIRED: mapping is the engine's.
- [ ] T049 ARBORA-IDENTITY-R009.2 OIDC authentication flow (rollup).
- [x] T050 ARBORA-IDENTITY-R009.2.1 RETIRED: mapping is the engine's.
- [x] T051 ARBORA-IDENTITY-R009.2.2 ID-token validation inputs and typed refusal.
- [x] T052 ARBORA-IDENTITY-R009.2.3 OIDC callback wiring.
- [x] T053 ARBORA-IDENTITY-R010.1 Typed LDAPS bind-config model.
- [ ] T054 ARBORA-IDENTITY-R010.2 Directory bind and group sync (rollup).
- [x] T055 ARBORA-IDENTITY-R010.2.1 Group-DN-to-role mapping evaluation.
- [x] T056 ARBORA-IDENTITY-R010.2.2 Bind through an injected directory port.
- [ ] T057 ARBORA-IDENTITY-R010.2.3 Scheduled group sync (rollup).
- [x] T058 ARBORA-IDENTITY-R010.2.3.1 Pure sync plan.
- [ ] T059 ARBORA-IDENTITY-R010.2.3.2 Scheduled directory sync apply.
- [ ] T060 ARBORA-IDENTITY-R010.2.4 Live directory probe.
- [ ] T061 ARBORA-IDENTITY-R012 Native SAML service provider (rollup).
- [x] T062 ARBORA-IDENTITY-R011.1 Typed SCIM service-credential model.
- [ ] T063 ARBORA-IDENTITY-R011.2 SCIM server surface (rollup).
- [x] T064 ARBORA-IDENTITY-R011.2.1 Typed SCIM User resource model.
- [x] T065 ARBORA-IDENTITY-R011.2.2 SCIM credential check.
- [x] T066 ARBORA-IDENTITY-R011.2.3 SCIM create/patch/deactivate handlers.
- [ ] T067 ARBORA-IDENTITY-R011.2.4 SCIM route registration.
- [x] T068 ARBORA-IDENTITY-R012.1 Typed SAML service-provider model.
- [ ] T069 ARBORA-IDENTITY-R012.2 SAML assertion verification and sign-in (rollup).
- [x] T070 ARBORA-IDENTITY-R012.2.1 Typed parsed-assertion model and condition checks.
- [x] T071 ARBORA-IDENTITY-R012.2.2 Signature verification through an injected verifier port.
- [ ] T072 ARBORA-IDENTITY-R012.2.3 SAML replay check and sign-in wiring (rollup).
- [x] T073 ARBORA-IDENTITY-R012.2.3.1 Replay check through a seen-assertion-id store port.
- [x] T074 ARBORA-IDENTITY-R012.2.3.2 SAML sign-in handler.
- [ ] T075 ARBORA-IDENTITY-R012.2.4 Live SAML provider sign-in probe.
- [ ] T076 ARBORA-IDENTITY-R013 Identity CLI commands and doctor diagnostics (rollup).
- [ ] T077 ARBORA-IDENTITY-R014 Shared RBAC decision oracle across identity modes.
- [ ] T078 ARBORA-IDENTITY-R015 Identity operations documentation and cutover runbook.
- [ ] T079 ARBORA-IDENTITY-R016 Optional SMTP adapter for identity email.
- [x] T080 ARBORA-IDENTITY-R016.1 Arbora-side mail capability model.
- [ ] T081 ARBORA-IDENTITY-R016.2 SMTP send transport for identity email.
- [ ] T082 ARBORA-IDENTITY-R017 Remove the unauthenticated opt-out (rollup).
- [x] T083 ARBORA-IDENTITY-R017.1 Client entry-point token audit registry.
- [ ] T084 ARBORA-IDENTITY-R017.2 Engine opt-out removal.
- [ ] T085 ARBORA-IDENTITY-R017.3 Bearer model.
- [ ] T086 ARBORA-IDENTITY-R017.4 Bearer verification behaviour.
- [ ] T087 ARBORA-IDENTITY-R017.5 Bearer ingress wiring.
- [ ] T088 ARBORA-IDENTITY-R017.6 Bearer refusals.
- [ ] T089 ARBORA-IDENTITY-R017.7 Bearer evidence.
- [ ] T090 ARBORA-IDENTITY-R017.8 Bearer hot-path proof.
- [ ] T9190 [US1] ARBORA-IDENTITY-R017.10 A connector proves who it is with a short token of its own workload.
- [ ] T9143 [US1] ARBORA-IDENTITY-R017.9 The service credential of arbora opens no door of arbora.
- [ ] T091 ARBORA-IDENTITY-R018 Identity administration operations (rollup).
- [ ] T092 ARBORA-IDENTITY-R019 Access operations for elevation and approval decisions (rollup).
- [ ] T093 ARBORA-IDENTITY-R019.1 Resource access model.
- [ ] T094 ARBORA-IDENTITY-R019.2 Resource grant evaluation.
- [ ] T095 ARBORA-IDENTITY-R019.3 Resource gate wiring at fleet.call.
- [ ] T096 ARBORA-IDENTITY-R019.4 Resource gate refusals.
- [ ] T097 ARBORA-IDENTITY-R019.5 Resource access evidence.
- [ ] T098 ARBORA-IDENTITY-R019.6 Resource access hot-path proof.
- [ ] T099 ARBORA-IDENTITY-R020 Domain scope registry covers finance, fleet, loops and ops.
- [x] T100 ARBORA-IDENTITY-R021 Identity wiring depends only on identity ports.
- [ ] T101 ARBORA-IDENTITY-R022 Fleet authorization fails closed on exact scopes.
- [ ] T102 ARBORA-IDENTITY-R023 Native self-refreshing credentials for MCP clients (rollup).
- [ ] T103 ARBORA-IDENTITY-R023.1 Credential reuse model.
- [ ] T104 ARBORA-IDENTITY-R023.2 Credential reuse behaviour.
- [ ] T105 ARBORA-IDENTITY-R023.3 Credential reuse wiring.
- [ ] T106 ARBORA-IDENTITY-R023.4 Credential reuse refusals.
- [ ] T107 ARBORA-IDENTITY-R023.5 Credential reuse evidence.
- [ ] T108 ARBORA-IDENTITY-R023.6 Credential reuse hot-path proof.
- [ ] T109 ARBORA-IDENTITY-R024 Committed browser and SSO provider probe.
- [ ] T110 ARBORA-IDENTITY-R025 Register identity operations in the registry.
- [ ] T111 ARBORA-IDENTITY-R026 Hosted sessions are attributed to a client and segmented by principal (rollup).
- [ ] T112 ARBORA-IDENTITY-R026.1 Client session record.
- [ ] T113 ARBORA-IDENTITY-R026.2 Record at session open.
- [ ] T197 [US1] ARBORA-IDENTITY-R026.9 First boot claims the engine identity store and provisions the agent runners. Bound to tests/skills/test_first_boot_identity_claim.py. Size: S, 1 PR, 1 hour.
- [ ] T198 [US1] ARBORA-IDENTITY-R026.10 Arbora fetches and renews the identity broker's token. Bound to tests/identity/test_broker_token.py. Size: S, 1 PR, 3 hours.
- [ ] T114 ARBORA-IDENTITY-R026.3 Runs carry the session id.
- [ ] T115 ARBORA-IDENTITY-R026.4 Audit event per run.
- [ ] T116 ARBORA-IDENTITY-R026.5 Caller-scoped client listing.
- [ ] T117 ARBORA-IDENTITY-R026.6 User and service account parity.
- [ ] T118 ARBORA-IDENTITY-R026.7 Cross-client denial is uniform.
- [ ] T119 ARBORA-IDENTITY-R650 External policy sync renders the engine's row-visibility bundle and fails closed.
- [ ] T120 ARBORA-IDENTITY-R029.1 Run lease renewal.
- [ ] T121 ARBORA-IDENTITY-R029.2 Stop conditions.
- [ ] T122 ARBORA-IDENTITY-R029.3 Inheritance and audit.
- [ ] T123 ARBORA-IDENTITY-R004.7 Explicit WebUI identity-mode composition.
- [ ] T124 ARBORA-IDENTITY-R004.4 Host browser-session adapter.
- [ ] T125 ARBORA-IDENTITY-R004.5 Same-owner HTTP dispatch fence.
- [ ] T126 ARBORA-IDENTITY-R004.6 A write needs only its confirmation.
- [x] T127 ARBORA-IDENTITY-R004.7.1 Host mode configuration source contract.
- [ ] T128 ARBORA-IDENTITY-R004.7.2 Installed identity-mode startup qualification.
- [x] T129 ARBORA-IDENTITY-R004.4.1 Bound HTTP adapter source contract.
- [ ] T130 ARBORA-IDENTITY-R004.4.2 Installed browser identity lifecycle qualification.
- [x] T131 ARBORA-IDENTITY-R004.5.1 Private same-owner dispatch source contract.
- [x] T132 ARBORA-IDENTITY-R004.5.2 Canonical WebUI factory safety source contract.
- [ ] T133 ARBORA-IDENTITY-R004.5.3 Installed dispatch and streaming qualification.
- [ ] T134 ARBORA-IDENTITY-R013.1 CLI skeleton with claim and link-claim.
- [ ] T135 ARBORA-IDENTITY-R013.2 CLI transition, reset-admin and rotate.
- [ ] T136 ARBORA-IDENTITY-R013.3 Doctor diagnostics for exposed mode and generated secret.
- [ ] T1360 ARBORA-IDENTITY-R013.4 The first approver is added on the host. Size: S, 1 PR, 3 hours.
- [ ] T1361 ARBORA-IDENTITY-R013.5 Each host identity command makes itself a credential for one run. Size: S, 1 PR, 3 hours.
- [ ] T1362 ARBORA-IDENTITY-R013.6 The sign-in page can say that no administrator exists. Size: S, 1 PR, 1 hour.
- [ ] T1363 ARBORA-IDENTITY-R013.7 An installation whose approvers can not approve any more gets one more on the host. Size: S, 1 PR, 2 hours.
- [ ] T1364 ARBORA-IDENTITY-R013.8 The identity broker has its own entry in the engine's directory. Size: S, 1 PR, 4 hours.
- [ ] T1365 ARBORA-IDENTITY-R012.2.3.3 A SAML sign-in starts at arbora, in the same browser. Size: S, 1 PR, 4 hours.
- [ ] T137 ARBORA-IDENTITY-R014.1 Mode transition operation.
- [ ] T138 ARBORA-IDENTITY-R018.1 Identity operations module and port.
- [ ] T139 ARBORA-IDENTITY-R018.2 Self operations.
- [ ] T140 ARBORA-IDENTITY-R018.3 User, session, API key and service account operations.
- [ ] T141 ARBORA-IDENTITY-R018.4 Role, group and provider operations.
- [ ] T142 ARBORA-IDENTITY-R018.5 Policy, mode, issuer, audit and SCIM client operations.
- [ ] T143 ARBORA-IDENTITY-R018.6 Admin gate.
- [ ] T144 ARBORA-IDENTITY-R018.7 Identity operations served parity.
- [ ] T145 ARBORA-IDENTITY-R019.7 Register approvals operations.
- [ ] T171 ARBORA-IDENTITY-R019.8 A held action files its approval as an engine control lease: `arbora/api/ops/action_approvals.py` files, judges and claims through the one approval check; L2 tests and the L4 real-boot test.
- [ ] T172 ARBORA-IDENTITY-R019.9 Every approval door is the served approval operations: the two fleet routes call `approvals.list`, `approvals.get` and `approvals.decide`.
- [ ] T146 ARBORA-IDENTITY-R651 Share grant and revoke operations.
- [ ] T147 ARBORA-IDENTITY-R652 Graph ownership plan and apply operations.
- [ ] T191 ARBORA-IDENTITY-R653 Tracebacks never carry token material into a log.
- [ ] T148 ARBORA-IDENTITY-R030 Coding clients and terminal UIs authenticate natively (rollup).
- [ ] T149 ARBORA-IDENTITY-R030.1 Deliver `arbora clients enroll` creates one machine client.
- [ ] T150 ARBORA-IDENTITY-R030.2 Deliver `arbora token` prints a fresh bearer token for a header helper.
- [ ] T151 ARBORA-IDENTITY-R030.3 The served endpoint publishes protected-resource metadata.
- [x] T152 ARBORA-IDENTITY-R027.1 Lease state enum, event enum and the one `transition` function. Evidence: `tests/security/test_credential_lease_machine.py::test_legal_edge`.
- [x] T153 ARBORA-IDENTITY-R027.2 Renew at 50% of the lifetime; `Degraded` with jittered exponential backoff. Evidence: `tests/mcp_server/test_process_authority_renewal.py::test_renewal_starts_at_half_lifetime_and_backs_off_with_jitter`.
- [x] T154 ARBORA-IDENTITY-R027.3 Recovery edge `Degraded` and `Expired` to `Live`, guarded by unchanged identity. Evidence: `tests/mcp_server/test_process_authority_renewal.py::test_outage_longer_than_ttl_recovers_without_restart`.
- [x] T155 ARBORA-IDENTITY-R027.4 Typed refusal of illegal lease transitions. Evidence: `tests/security/test_credential_lease_machine.py::test_every_illegal_pair_is_refused_and_state_is_unchanged`.
- [x] T156 ARBORA-IDENTITY-R027.5 Derive readiness from the lease state; delete the failure global. Evidence: `tests/observability/test_runtime_health.py::test_readiness_reason_follows_lease_state_with_no_separate_global`.
- [x] T157 ARBORA-IDENTITY-R027.6 Describe the lease machine in the ontology. Evidence: `tests/ontology/test_credential_lease_machine_description.py::test_every_state_and_transition_rolls_up_to_the_core_classes`.
- [x] T158 ARBORA-IDENTITY-R027.7 Wire the supervisor, loop and readiness to the lease machine; hot-path proof. Evidence: `tests/mcp_server/test_process_authority_renewal.py::test_supervisor_drives_the_lease_through_an_outage_and_ready_follows`.
- [x] T159 ARBORA-IDENTITY-R030.4 Arbora owns its OAuth client contract (rollup). Evidence: `tests/identity/test_client_contract_served.py::test_deleted_native_client_is_recreated_and_readiness_follows`.
- [x] T160 ARBORA-IDENTITY-R030.4.1 Declare the client contract once; render the admin requests from it. Evidence: `tests/identity/test_client_contract.py::test_native_client_is_public_pkce_with_declared_scopes`.
- [x] T161 ARBORA-IDENTITY-R030.4.2 Client contract reconciler state machine, interval, backoff and typed refusal. Evidence: `tests/identity/test_client_contract_machine.py::test_legal_edge`.
- [x] T162 ARBORA-IDENTITY-R030.4.3 Report `identity` in readiness from the reconciler state. Evidence: `tests/observability/test_identity_contract_readiness.py::test_identity_check_follows_contract_state`.
- [x] T163 ARBORA-IDENTITY-R030.4.4 Keep dynamic client registration as the fallback while degraded. Evidence: `tests/identity/test_client_contract_served.py::test_degraded_contract_keeps_registration_in_metadata`.
- [x] T164 ARBORA-IDENTITY-R030.4.5 Describe the client contract machine in the ontology. Evidence: `tests/ontology/test_client_contract_machine_description.py::test_classes_roll_up_to_the_core_classes`.
- [x] T165 ARBORA-IDENTITY-R030.4.6 The command `arbora identity reconcile` runs one pass. Evidence: `tests/identity/test_client_contract.py::test_reconcile_command_prints_state_and_exit_code`.
- [ ] T166 ARBORA-IDENTITY-R030.4.7 Derive the native redirect URIs and default scopes from the harness profile table.
- [x] T167 ARBORA-IDENTITY-R030.4.8 Advertise the native sign-in scopes in the protected-resource metadata and the challenge. Evidence: `tests/identity/test_native_signin_scopes.py::test_metadata_scopes_supported_equal_the_native_contract_scopes`.
- [x] T168 ARBORA-IDENTITY-R030.4.9 Report every identity contract state in readiness. Evidence: `tests/identity/test_native_signin_scopes.py::test_readiness_reports_each_identity_state`.
- [x] T169 ARBORA-IDENTITY-R004.7.3 Explicit no-auth composes the web UI read routes. Size: S, 1 PR, 2 hours.
- [x] T170 ARBORA-IDENTITY-R004.10 An optional sandbox principal exercises authenticated paths on loopback. Size: M, 1 PR, 4 hours.
- [ ] T171 ARBORA-IDENTITY-R004.10.1 The sandbox may mint a second principal in a second tenant for cross-tenant tests. Size: M, 1 PR, 4 hours.
- [ ] T171 ARBORA-IDENTITY-R001.1 Elevation operations carry typed params, results and refusals in the generated schema. Size: S, 1 PR, 2 hours.
- [ ] T172 ARBORA-IDENTITY-R006.3 A signed-in person enrolls and manages second factors through served operations. Size: M, 1 PR, 4 hours.
- [ ] T9142 [US1] ARBORA-IDENTITY-R019.10 A policy rule can end by itself.
- [ ] T173 ARBORA-IDENTITY-R006.4 The WebAuthn sign-in challenge is issued by a begin route. Size: S, 1 PR, 2 hours.
- [ ] T174 ARBORA-IDENTITY-R018.8 Identity operation names are the registry names, and the admin console gaps are served. Size: M, 1 PR, 4 hours.
- [ ] T175 ARBORA-IDENTITY-R006.2.1 TOTP routes pass through to the engine, which holds the secret. Size: S, 1 PR, 2 hours.
- [ ] T176 ARBORA-IDENTITY-R006.2.2 The WebAuthn finish route verifies origin and counter. Size: S, 1 PR, 2 hours.
- [ ] T177 ARBORA-IDENTITY-R006.2.3 The recovery route consumes a one-use code and group enforcement holds the login incomplete. Size: S, 1 PR, 2 hours.
- [x] T178 ARBORA-IDENTITY-R012.2.5 SAML response reader over a maintained signature library.
- [x] T179 [US1] ARBORA-IDENTITY-R031 Native-client reconciliation is provider-neutral (rollup)
- [x] T180 [US1] ARBORA-IDENTITY-R031.1 One registrar port with a realm admin adapter and a dynamic registration adapter
- [x] T181 [US1] ARBORA-IDENTITY-R031.2 The supervisor and the provisioner build the registrar through one factory
- [x] T182 [US1] ARBORA-IDENTITY-R031.3 Prove convergence through either registrar
- [x] T183 [US1] ARBORA-IDENTITY-R032 A forwarded fleet call carries an audience-scoped credential (rollup)
- [x] T184 [US1] ARBORA-IDENTITY-R032.1 Mint one audience-bound credential per forwarded call
- [x] T185 [US1] ARBORA-IDENTITY-R032.2 Every fleet call path attaches the forward credential
- [x] T186 [US1] ARBORA-IDENTITY-R032.3 Prove forwarding is audience-scoped end to end
- [x] T187 [US1] ARBORA-IDENTITY-R033 Tenant resolution from IdP claims is configured (rollup)
- [x] T188 [US1] ARBORA-IDENTITY-R033.1 Ordered tenant rules replace the fixed claim key list
- [x] T189 [US1] ARBORA-IDENTITY-R033.2 Every admission path resolves the tenant through the rules, and the IdP doc
- [x] T190 [US1] ARBORA-IDENTITY-R033.3 Prove a group-derived tenant reaches the engine actor
- [x] T191 [US1] ARBORA-IDENTITY-R030.3.1 Publish protected-resource metadata for the operation API
- [x] T193 [US1] ARBORA-IDENTITY-R029.4 Pass the caller's `session_ref` into the run lease at run start with `test_run_lease_carries_the_caller_session_ref`.
- [ ] T194 [US1] ARBORA-IDENTITY-R654 Rewrite the ownership operations against the engine's recorded ownership fact. Size: S, 1 PR, 4 hours.
- [ ] T195 [US1] ARBORA-IDENTITY-R005.2 Run the account ceremonies against the engine. Size: S, 1 PR, 4 hours.
- [ ] T196 [US1] ARBORA-IDENTITY-R652 Serve the graph ownership plan and apply operations. Size: S, 1 PR, 4 hours.
- [ ] T204 [US1] ARBORA-IDENTITY-R660.1 A held target action files one control lease of the target session, the tool and the digest. Size: S, 1 PR, 2 hours.
- [ ] T205 [US1] ARBORA-IDENTITY-R660.2 Dispatch proceeds only under a consumed, unexpired lease of the same request digest. Size: S, 1 PR, 2 hours.
- [ ] T206 [US1] ARBORA-IDENTITY-R660.3 The approval gate attaches at the one fleet call handler for every door. Size: S, 1 PR, 2 hours.
- [ ] T201 [US1] ARBORA-IDENTITY-R660.4 The hot-path proof counts one lease probe per dispatch. Size: S, 1 PR, 1 hour.
- [ ] T198 [US1] ARBORA-IDENTITY-R034 Setup asks the first owner once whether they approve every kind themselves. Size: S, 1 PR, 3 hours.
  - Files: `arbora/api/ops/identity.py`, `arbora/api/engine_errors.py`, `arbora/skills/arbora-deployment/references/first-boot-verification.md`, new: `tests/identity/test_owner_approver_choice_served.py`.
  - Types: `OwnerApproverOffer` (`state: Literal["unasked","accepted","declined"]`, `groups: list[ApproverGroup]`, `list_digest: str`, `question: str`); `ApproverGroup` (`group_id: str`, `scopes: list[str]`, `approves: str`); `OwnerApproverChoice` (`choice: Literal["accept","decline"]`, `list_digest: str`).
  - Wire: `identity.owner_approvers.get` (verb ask, scope `identity:read`) and `identity.owner_approvers.choose` (verb manage, scope `identity:admin`, `Confirm.PLAN`, idempotency key). Wire change: yes (two operations).
  - Refusal triggers: IDENTITY_OWNER_CHOICE_ANSWERED: the question was answered; IDENTITY_OWNER_NOT_SOLE: another active person exists or the caller is not a person acting for itself; IDENTITY_OWNER_REAUTH_REQUIRED: no fresh second factor in the session; IDENTITY_OWNER_LIST_CHANGED: the list changed since it was read (all four added to `arbora/api/engine_errors.py`); SCOPE_DENIED: the caller lacks the scope (declared in `arbora/api/errors.py`)
  - Machine: the engine machine of `MEDULLA-IDENTITY-R774`; arbora holds no state.
  - Storage: n/a: no arbora store. Migration: none.
  - Flags: no feature flag and no setting.
  - Semantics: concurrency: the engine lets one answer win; idempotency: the envelope key replays the stored result; durability: the engine commit.
  - Limits: second factor at most 300 seconds old; one sentence of at most 200 characters for each group.
  - Observability: trace event `owner_approvers_answered` with the choice and the list digest.
  - Security: the evidence comes from the session record and never from the params; the caller names no principal.
  - Out of scope: the page that asks the question (the frontends) and the membership of more people (ARBORA-IDENTITY-R035).
  - Accept: `uv run pytest tests/identity/test_owner_approver_choice_served.py`.
  - Docs: the first-boot checklist of the arbora-deployment skill.
- [ ] T199 [US1] ARBORA-IDENTITY-R035 Adding or removing an approver is a request that one person approves. Size: S, 1 PR, 3 hours.
  - Files: `arbora/api/ops/identity.py`, new: `arbora/api/ops/governed.py`, `arbora/api/engine_errors.py`, new: `tests/identity/test_approver_membership_door.py`.
  - Types: the answer of `identity.groups.set_members` gains `pending: list[PendingMemberChange]` with `PendingMemberChange` (`action_id: str`, `principal_id: str`, `change: Literal["add","remove"]`) and `notice: str | None`.
  - Wire: `identity.groups.set_members` keeps its name and params. Wire change: yes (two additive answer fields).
  - Refusal triggers: IDENTITY_APPROVER_CHANGE_UNAPPROVED: the engine refused a member write without an approved action (new entry in `arbora/api/engine_errors.py`); REAUTH_REQUIRED: the first member of `access-approvers` is added without a fresh second factor (declared in `arbora/api/errors.py`); SCOPE_DENIED: the caller lacks `identity:admin` (declared in `arbora/api/errors.py`)
  - Machine: the engine machine of the governed action; arbora holds no state.
  - Semantics: concurrency: each request is one engine action; idempotency: propose is idempotent by its bound digest; durability: engine records.
  - Limits: at most 50 changed persons in one call.
  - Observability: trace event `approver_change_proposed` with the group and the count.
  - Security: the scope `identity:admin` proposes and never approves; the second factor comes from the session record.
  - Out of scope: the rule itself and the 24 hours (the engine).
  - Accept: `uv run pytest tests/identity/test_approver_membership_door.py`.
  - Docs: the group section of `docs/identity.md`.
- [ ] T200 [US1] ARBORA-IDENTITY-R036 A recovery of the approver group is reported on every channel. Size: S, 1 PR, 2 hours.
  - Files: new: `arbora/identity/recovery_notice.py`, new: `tests/identity/test_approver_recovery_notice.py`.
  - Types: `RecoveryNotice` (frozen: `audit_id: str`, `at_ms: int`, `wait_until_ms: int`); `RecoveryNoticeWorker(read, send, close, interval_s=60)` with `tick() -> bool`.
  - Wire: n/a: no new operation; the session read gains `security_notice: str | None`. Wire change: yes (one additive field).
  - Refusal triggers: none: the row refuses nothing.
  - Machine: the engine states `open` and `delivered`.
  - Semantics: concurrency: ticks never overlap; idempotency: the audit id is the key of each send; durability: the notice stays open in the engine until it is closed.
  - Limits: one tick each 60 seconds, 10 seconds for each send, at most 32 channels.
  - Observability: trace event `recovery_notice_sent` with the audit id and the count of channels.
  - Security: the message holds no person, account, host or address.
  - Out of scope: the recovery itself (the engine).
  - Accept: `uv run pytest tests/identity/test_approver_recovery_notice.py`.
  - Docs: the recovery section of `docs/identity.md`.
- [ ] T202 [US1] ARBORA-IDENTITY-R660.5 split the computer-use rule by target class; bind `tests/access/test_computer_use_approvals.py::test_the_target_class_decides_the_tier_and_no_rule_relaxes_it` (planned).
- [ ] T203 [US1] ARBORA-IDENTITY-R660.6 gate the session open; bind `tests/access/test_computer_use_approvals.py::test_a_session_open_needs_an_exact_approval_and_never_replaces_consent` (planned).
- [ ] T207 [US1] ARBORA-IDENTITY-R013.10 Add the recovery option of the approver command.
- [ ] T208 [US1] ARBORA-IDENTITY-R051 Offer no operation to people that no person can call; bind `tests/access/test_own_right_real_engine.py::test_a_question_that_only_a_service_may_ask_is_answered_for_a_person`.
  - Files: new: `arbora/identity/recover_approver.py`, new: `tests/identity/test_recover_approver.py`.
  - Outcome: The test must also prove the wait of 24 hours, the ended sessions and the notice.
  - Refusal triggers: NOT_AN_ACTIVE_PERSON, APPROVER_NOT_FOUND, NOT_CONFIRMED.
  - Release: the release after the current one, or earlier.
  - Accept: `pytest tests/identity/test_recover_approver.py::test_a_locked_out_approver_is_replaced_on_the_host -q`.
- [ ] T9477 [US1] ARBORA-IDENTITY-R056 One command prepares the sign-in through the configured provider. Size: M, 1 PR, 4 hours.
- [ ] T208 [US1] ARBORA-IDENTITY-R053 Carry the caller's context into the three helper threads.
  - Files: `arbora/fleet_tool_call.py`, `arbora/api/domain/mcp_server/backing/context_helpers.py`, `arbora/messaging/service.py`, new: `tests/security/test_caller_in_threads.py`.
  - Accept: `pytest tests/security/test_caller_in_threads.py -q`.
- [ ] T209 [US1] ARBORA-IDENTITY-R053.1 Remove the fallback to the process session.
  - Files: `arbora/mcp_server/served_engine.py` and the background tasks of the host.
  - Release: the release after the current one.
