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
| `ARBORA-INGRESS-R001.1` | `tests/deployment/test_public_ingress_identity.py::test_valid_mapping_renders_deterministic_redacted_profile` and `tests/deployment/test_public_ingress_identity.py::test_unknown_field_refuses` (T-IN-01, T-IN-02) | Written |
| `ARBORA-INGRESS-R001.2` | `tests/deployment/test_public_ingress_identity.py::test_profile_renders_origin_callback_and_proxy` (T-IN-03, T-IN-04) | Written |
| `ARBORA-INGRESS-R001.3` | `tests/deployment/test_public_ingress_identity.py::test_legacy_redirect_is_bounded` (T-IN-07, T-IN-08) | Written |
| `ARBORA-INGRESS-R001.4` | `tests/qualification/identity/test_cutover_probe.py::test_cutover_probe_signs_in_on_new_hostname` (T-IN-10) | Written |

## Release proof

Record the exact commit, CI URL, `uv run pytest` result, `uv build --wheel` artifact digest, cccc/KISS/Dupehound/jscpd scanner results and hosted probe receipt separately. A source test cannot establish DNS, TLS, callback or served acceptance. Negative tests must inspect both HTTP result and absence of downstream engine effect. If a test is skipped, record its unmet fixture and keep acceptance open.

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-INGRESS-R001.1` | ARBORA-INGRESS-R001.1 (an unknown key, a bad TLS reference or a wildcard host refuses). | ARBORA-INGRESS-R001.1 (a missing key refuses and names the key). | n/a: a pure parse of one mapping. | n/a: the parse writes nothing. | n/a: the parse is deterministic. | n/a: an in-process parse bounded by the mapping size. | ARBORA-INGRESS-R001.1 (errors must never hold a secret value; see D-2). | ARBORA-INGRESS-R001.1 (an unsupported version refuses). |
| `ARBORA-INGRESS-R001.2` | ARBORA-INGRESS-R001.1 (a malformed profile refuses before the render). | ARBORA-INGRESS-R001.2 (a profile with no public ingress mapping refuses). | n/a: the render reads one profile file per command. | n/a: the summary writes nothing, and the generator writes one file in one call. | n/a: the render is deterministic, so a repeat writes the same file. | n/a: a local file render has no wait. | n/a: the operator command runs locally and shows secret references only. | ARBORA-INGRESS-R001.1 (the profile version gates the schema). |
| `ARBORA-INGRESS-R001.3` | ARBORA-INGRESS-R001.3 (a date that is not ISO or lies in the past refuses). | ARBORA-INGRESS-R001.3 (a hostname without a date refuses, since the pair is all or nothing). | n/a: a pure date comparison. | n/a: a refused profile renders nothing. | n/a: the result is deterministic for one render date. | ARBORA-INGRESS-R001.3 (the window is at most 90 days and the route drops after it). | n/a: the route keeps the same path and carries no credential. | ARBORA-INGRESS-R001.3 (the route ends after the cutover window). |
| `ARBORA-INGRESS-R001.4` | ARBORA-INGRESS-R001.4 (an origin that leaks key material fails the probe). | ARBORA-INGRESS-R001.4 (an endpoint that does not answer fails the probe). | n/a: the probe makes its reads in sequence. | ARBORA-INGRESS-R001.4 (a session-less request that succeeds fails the probe). | n/a: the probe reads only. | n/a: the probe script owns its request bounds. | ARBORA-INGRESS-R001.4 (a request with no session must be refused). | ARBORA-INGRESS-R001.3 (the legacy redirect serves clients of the prior hostname). |
