# ARBORA-INGRESS — Test specification

| Test ID | Requirement | Level | Fixture and input | Expected observation |
|---|---|---|---|---|
| T-IN-01 | IN-01 | Unit | Complete generic HTTPS profile, local OIDC metadata, reference-only secrets | Deterministic redacted render with exact host, callback and profile digest. |
| T-IN-02 | IN-01 | Unit | Missing TLS ref, malformed callback, HTTP non-loopback, unknown field | Each refuses with section/key diagnostic; no secret value appears. |
| T-IN-03 | IN-02 | Integration | Local TLS proxy with configured trust, authenticated request | Arbora gateway reaches existing identity middleware and expected application route. |
| T-IN-04 | IN-02 | Integration | Untrusted proxy sends forged forwarded host/scheme | Effective authority stays with transport Host or request is rejected. |
| T-IN-05 | IN-03 | Contract | Valid OIDC token, exact Host/Origin, tenant grant | Authorized read succeeds and engine sees verified principal/scope. |
| T-IN-06 | IN-03 | Contract | Missing/expired token, wildcard Host, wrong Origin, cross-tenant grant | 401/403 or profile refusal before mutation; no anonymous retry. |
| T-IN-07 | IN-04 | Integration | Explicit old/new origins, both callbacks, valid expiry | Only safe browser navigation redirects to new origin during the window. |
| T-IN-08 | IN-04 | Integration | Old API POST, credential-bearing URL, expired redirect | No redirect, no credential leak, no effect. |
| T-IN-09 | IN-05 | CI | Clean checkout, disposable loopback proxy and fake OIDC issuer | Required tests pass with no network host, private domain or live secret store. |
| T-IN-10 | IN-06 | Served | Exact image digest, generic test domain, local IdP, authenticated MCP and denied request | Receipt records TLS/issuer/callback, `tools/list`, denial, revision and no token/secret. |

## Row coverage

| Row | Test | State |
|---|---|---|
| `ARBORA-INGRESS-R001.1` | `tests/deployment/test_public_ingress_identity.py::test_valid_mapping_renders_deterministic_redacted_profile` and `tests/deployment/test_public_ingress_identity.py::test_unknown_field_refuses` and `tests/deployment/test_public_ingress_identity.py::test_tls_ref_refusal_names_the_reference_never_the_value` (T-IN-01, T-IN-02) | Written |
| `ARBORA-INGRESS-R001.2` | `tests/deployment/test_public_ingress_identity.py::test_profile_renders_origin_callback_and_proxy` (T-IN-03, T-IN-04) | Planned |
| `ARBORA-INGRESS-R001.3` | `tests/deployment/test_public_ingress_identity.py::test_legacy_redirect_is_bounded` (T-IN-07, T-IN-08) | Planned |
| `ARBORA-INGRESS-R001.4` | `tests/qualification/identity/test_cutover_probe.py::test_cutover_probe_signs_in_on_new_hostname` (T-IN-10) | Planned |

## Release proof

Record the exact commit, CI URL, `uv run pytest` result, `uv build --wheel` artifact digest, cccc/KISS/Dupehound/jscpd scanner results and hosted probe receipt separately. A source test cannot establish DNS, TLS, callback or served acceptance. Negative tests must inspect both HTTP result and absence of downstream engine effect. If a test is skipped, record its unmet fixture and keep acceptance open.

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-INGRESS-R001.1` | ARBORA-INGRESS-R001.1 (an unknown or missing key is not accepted, with PublicIngressProfileError naming the key, without an error code) | ARBORA-INGRESS-R001.1 (a malformed TLS reference names the key and the accepted forms and never echoes the value, without an error code) | n/a: the profile is a frozen value object, so no shared state changes | n/a: the profile is one value, so no partial profile is returned | n/a: a repeated parse of the same mapping gives the same profile | n/a: the profile check reads a mapping and waits for no limit | ARBORA-INGRESS-R001.1 (a callback outside the origin, a non-loopback HTTP origin and a wildcard host or proxy are not accepted, without an error code) | n/a: the row adds one value object and stores no data |
| `ARBORA-INGRESS-R001.2` | n/a: the renderer reads the validated profile and takes no free input | n/a: the renderer reads the profile it is given and calls no service | n/a: each render writes its own rendered files and shares no write | n/a: the renderer writes rendered files only, so a failed render changes no live config | n/a: a repeated render from the same profile writes the same files | n/a: the render reads the profile and waits for no limit | n/a: the renderer emits references from the profile and grants no access | ARBORA-INGRESS-R001.2 (the browser boundary reads its origin from the runtime config that the render sets) |
| `ARBORA-INGRESS-R001.3` | ARBORA-INGRESS-R001.3 (a redirect date beyond 90 days is refused with LEGACY_REDIRECT_TOO_LONG) | n/a: the route is emitted from the profile and calls no other service | n/a: each render emits its own route and shares no write | n/a: the render writes rendered files only, and the refused date adds no route | n/a: a repeated render with the same date emits the same route | ARBORA-INGRESS-R001.3 (the legacy host answers 308 to the same path until the set date, and the route is omitted after it) | n/a: the redirect grants no access and carries no credential | ARBORA-INGRESS-R001.3 (the legacy hostname and its redirect date are added to the public ingress profile) |
| `ARBORA-INGRESS-R001.4` | n/a: the probe takes the origin it is given and the test sends fixed requests | n/a: the test serves the endpoints from a loopback stand in, so no live endpoint is missing | n/a: the probe sends one request at a time and shares no write | ARBORA-INGRESS-R001.4 (the probe fails when the origin leaks private key material or answers a session-less request) | n/a: a repeated probe sends the same requests and reads the same answers | n/a: the probe reads the answers and waits for no limit | ARBORA-INGRESS-R001.4 (the probe expects a refusal of a request with no session; the row names no error code for this refusal) | n/a: the row adds one test module and no production code |
