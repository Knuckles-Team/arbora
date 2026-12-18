
## R032 names the real forwarding paths and the two credential models

The served `fleet.call` reaches a connector through the gateway and the child transport. A child is
called under exactly one of two models: the service credential of Arbora itself (the default, and the
only model a child has without further declaration), or the audience-bound credential of the verified
caller (a child that declares `forward_credential: true`). The caller's raw token is forwarded under
neither. The served proof enters the registry `invoke` for `fleet.call` and drives the real child
transport over fixture children, so the opt-in is proven against both models. The direct
`call_fleet_tool` path, used by tools that call a delegate by name, always carries the credential or
refuses before any network I/O.

## R031 and R032 close their production gaps

The dynamic registrar writes the client secret and the registration record through arbora's own
secret store, not a private file, and the refusal codes are spelled as the rows spell them. The
forwarded assertion is signed by a process key whose public half is served at a well-known route, so
a downstream server can validate the audience; the token-exchange mode reads the declared exchange
endpoint and client through the same settings the service identity uses and refuses when they are
missing, so neither mode is left half wired.

## Grounding

- The MCP endpoint already publishes protected-resource metadata when a public base URL is set: `arbora/mcp_server/backing/server_auth.py:161`, row `ARBORA-IDENTITY-R030.3`.
- The operation API answers a tokenless request with a bare `Bearer` challenge: `arbora/api/http/routes.py:56`.
- The operation API is mounted at `/api/v1`: `arbora/mcp_server/composition.py:1000`.
- The sign-in scopes come from one list: `arbora/identity/ports.py:19`, row `ARBORA-IDENTITY-R030.4.8`.
- The phone app reads the issuer from a setting because the door publishes no document for its operation API (consumer row `UNDERSTORY-ACCESS-R001`).
- The scope registry reads the engine method catalog once on first use: `arbora/security/scope_registry.py:111`, row `ARBORA-IDENTITY-R002.1`.
- A connector registers its served scopes through one function: `arbora/security/scope_registry.py:115`, row `ARBORA-IDENTITY-R002.2`.
- The elevation handlers live in the served access module: `arbora/api/ops/access_service.py:87`, row `ARBORA-IDENTITY-R001`.
- The browser boundary is composed in one place: `arbora/mcp_server/browser_composition.py:144`, row `ARBORA-IDENTITY-R005`.
- The same-owner fence runs before each browser invocation: `arbora/api/http/browser_auth.py:118`, row `ARBORA-IDENTITY-R004.5.1`.
- The local issuer signs the bearer tokens: `arbora/identity/issuer.py:117`, row `ARBORA-IDENTITY-R003`.
- The access policy step of the invoke pipeline is `_policy`: `arbora/api/invoke/pipeline_authority.py:44`, row `ARBORA-IDENTITY-R019.3`.
- A resource request refuses an invalid field with a prefixed code: `arbora/access/resource_grants.py:50`, row `ARBORA-IDENTITY-R019.1`.
- Resource, credential and delegation events go to one audit function: `arbora/security/audit_event.py:26`, row `ARBORA-IDENTITY-R019.5`.
- The process credential lease holds one state field: `arbora/security/actor_context.py:195`, row `ARBORA-IDENTITY-R027.1`.
- Readiness derives its reason from the registered lease: `arbora/observability/runtime_health.py:820`, row `ARBORA-IDENTITY-R027.5`.
- The client contract machine declares its states: `arbora/identity/client_contract.py:295`, row `ARBORA-IDENTITY-R030.4.2`.
- The delegated bearer is resolved in the child transport: `arbora/fleet/child_transport.py:514`, row `ARBORA-IDENTITY-R028.3`.

## Assumptions

- A-1: The operation API is its own protected resource, distinct from the MCP endpoint. Status: decided D-1. Decision: `ARBORA-IDENTITY-R030.3.1` publishes a second document for the resource `<public base URL>/api/v1`, as RFC 9728 places it under the resource path.
- A-2: The metadata needs no new configuration. Status: resolved-by-fact `arbora/mcp_server/backing/server_auth.py:181`. Decision: the row reads the public base URL and issuer values the MCP metadata already reads.
- A-3: A clause describes what the cited code does today. Status: decided D-2. Decision: where a row and its code differ, the clauses follow the code and the difference is a contradiction below.
- A-4: A row whose only refusal is a single-word code still states that code. Status: decided D-3. Decision: the row writes `Refuses: none.` and names the code in its Outcome and failure-mode cells.
- A-5: A test file a row names but the repository lacks is planned. Status: decided D-4. Decision: the row marks that path `(planned)` and keeps its bound test name.

## Gap sweep

- crud: ARBORA-IDENTITY-R018.3
- consumers: ARBORA-IDENTITY-R030.3.1, ARBORA-IDENTITY-R026.5
- config: ARBORA-IDENTITY-R004.7.1, ARBORA-IDENTITY-R033.1
- docs: ARBORA-IDENTITY-R015
- observability: ARBORA-IDENTITY-R017.7, ARBORA-IDENTITY-R026.4, ARBORA-IDENTITY-R027.5
- security-privacy: ARBORA-IDENTITY-R030.3.1, ARBORA-IDENTITY-R653
- performance: ARBORA-IDENTITY-R017.8, ARBORA-IDENTITY-R019.6
- deploy: ARBORA-IDENTITY-R030.3.1, ARBORA-IDENTITY-R004.10
- non-goals: n/a: claim mapping, policy storage and dynamic client registration stay with the engine or the fallback row

## Contradictions

- same-repo: C-1 to C-6 below. None found against `ARBORA-IDENTITY-R030.3`, which keeps the MCP document.
- cross-repo-index: none found. Every cited row of another repository exists in the index. The consumer row is `UNDERSTORY-ACCESS-R001`.
- constitution: none found. Tenant rules of `ARBORA-IDENTITY-R033.1` are admission settings, and the engine still decides access.
- ecosystem-boundaries: none found. The door owns admission, identity email and its metadata.
- C-1: `ARBORA-IDENTITY-R005.2` code uses a fixed 900 s reset token (`arbora/identity/account_ceremonies.py:35`), but `ARBORA-IDENTITY-R016.2` stated 1800 s and configurable. Resolution: decided D-5, and both rows now state 900 s.
- C-2: `ARBORA-IDENTITY-R019.9` states one decision across doors, but two decide paths use different idempotency keys (`arbora/api/ops/approvals.py:285` uses `decide:<id>:<decision>`; `arbora/access/approval_leases.py:206` uses `decide:<id>`). Resolution: resolved: `ARBORA-IDENTITY-R019.9` now states both keys and the cross-door outcome.
- C-3: Several rows describe wiring the code lacks. Examples are `ARBORA-IDENTITY-R002.2`, `ARBORA-IDENTITY-R016.2`, `ARBORA-IDENTITY-R029.4`, `ARBORA-IDENTITY-R029.6`, `ARBORA-IDENTITY-R019.2` and `ARBORA-IDENTITY-R007.2`. Resolution: decided D-6.
- C-4: Some rows name refusal codes the code declares but never returns. Examples are `BEARER_DUPLICATE_HEADER` (`arbora/security/bearer.py:47`) and the `ANSWER_*` codes of `ARBORA-IDENTITY-R004.9.3.2`. Resolution: decided D-2.
- C-5: `ARBORA-IDENTITY-R032.1` names the lease key of `ARBORA-IDENTITY-R027`, but `signed_assertion` signs with its own process key (`arbora/security/forward_credential.py:41`). Resolution: resolved: `ARBORA-IDENTITY-R032.1` now names the module's own import-time key.
- C-6: Some rows mark code planned that exists, for example `ARBORA-IDENTITY-R025` and `ARBORA-IDENTITY-R029.5`. Resolution: resolved: status is computed from the code and tests, so the marker changes nothing.

## Decisions

- D-1: The operation API publishes its own protected-resource document.
- D-2: Clauses follow the code. A `Refuses:` clause lists only codes the cited code returns.
- D-3: The readiness pattern needs an underscore in each code. A row that refuses only a single-word code, such as `UNAVAILABLE`, says `Refuses: none.` It names that code in its Outcome and failure-mode cells.
- D-4: A missing test file stays named and carries `(planned)`, so the bound test is not lost.
- D-5: `ARBORA-IDENTITY-R016.2` owns the reset lifetime. The 900 s value holds until that row lands its send path.
- D-6: A row keeps its specified behaviour when the code lacks the wiring. Its bound test proves the gap, and the computed status shows it.
- D-8: `ARBORA-IDENTITY-R004.1` keeps its specified refusal of every non-loopback bind. The code still admits one with `exposure_acknowledged`, so the row marks that as a code gap.
- D-7: Stale paths, line numbers and function names in rows were corrected from the code. Examples are `arbora/api/ops/access_service.py` and `arbora/mcp_server/browser_composition.py`.

## Alternatives

- Point the phone app at the MCP document. Rejected: that document names the MCP resource, so a client that checks the resource field against `/api/v1` refuses it.
- An arbora-specific discovery operation. Rejected: RFC 9728 is the standard document clients already read.
- Rewrite each row to match the code. Rejected: that changes the specified behaviour, so each gap is a contradiction instead.
- Delete the names of missing test files. Rejected: the bound test name is the contract the later change must meet.

## Review

- Author: spec-readiness author agent IDA
- Reviewer: spec-readiness reviewer agent IDB
- Sample: all 196 requirement rows were scanned mechanically for cited paths, symbols, line numbers and Refuses codes. 50 rows (25%) were opened against the code by hand.
- Hand-checked rows: R001, R001.1, R004.1, R004.2, R004.6, R005.2, R006.2.2, R006.4, R007.2, R009.2.2, R009.2.3, R010.2.3.2, R011.2.4, R012.2.3.2, R012.2.4, R013.1, R014.1, R016.2, R017.4, R017.5, R017.6, R018.8, R019.2, R019.7, R019.8, R019.9, R021, R022, R023.2, R023.4, R026.2, R028.3, R029.6, R030.1, R030.4.4, R032.1, R651, R652, R019.3, R019.4, R020, R023.1, R026.3, R027.1, R027.5, R029.4, R031.1, R004.8.2, R004.10.1, R006.2.3.
- R-1: R019.9 said the served and fleet doors share the key `decide:<id>`, but `approvals.decide` uses `decide:<id>:<decision>`, and no `approvals.grant` or `deny` operation is registered. Closed by: ARBORA-IDENTITY-R019.9
- R-2: R005.2 and R016.2 disagreed on the reset token lifetime; code fixes 900 s and no `identity.reset.token_ttl_seconds` setting exists. Closed by: ARBORA-IDENTITY-R016.2 and decided D-5
- R-3: R032.1 named the R027 lease key and a start-time mode refusal; code signs with its own import-time key and refuses at the first mint. Closed by: ARBORA-IDENTITY-R032.1
- R-4: R017.5 named `caller_for_request` and `verify_bearer`; code uses `_precheck_bearer` for MCP and `precheck_bearer` for REST, and MCP carries no 503. Closed by: ARBORA-IDENTITY-R017.5
- R-5: R030.4.4 cited `remote_oauth_broker.py`; the metadata is built by `_wrap_with_resource_metadata` only when a public base URL is set. Closed by: ARBORA-IDENTITY-R030.4.4
- R-6: R010.2.3.2 said deprovision removes the role set and uses `RegisterIdentity`; code disables the user, revokes sessions and leaves roles. Closed by: ARBORA-IDENTITY-R010.2.3.2
- R-7: R014.1 claimed a forward to `eg.security.IdentityModeTransition` and a bare epoch result; code uses the `config transition` port call and returns mode and epoch. Closed by: ARBORA-IDENTITY-R014.1
- R-8: R007.2 listed `OWNERSHIP_CHANGES_PRESENT`, which no served path returns; `advance_wizard` is unused. Closed by: ARBORA-IDENTITY-R007.2
- R-9: R652 claimed an approval reference and R651 claimed revoke takes `scope` and `grantees`; code passes neither. Closed by: ARBORA-IDENTITY-R652 and ARBORA-IDENTITY-R651
- R-10: R004.1 contradicted itself about the exposure acknowledgment and named a deleted helper; R004.2, R026.2, R001, R009.2.2, R028.3 and R018.8 cited absent symbols or false behaviour. Closed by: ARBORA-IDENTITY-R004.1 and decided D-8
- R-11: About 20 rows cited drifted line numbers or the old `pipeline.py::_policy`; corrected to the current lines. Closed by: ARBORA-IDENTITY-R019.3
- R-13: R029.4 said the verified bearer's session reference reaches the run lease; `bootstrap.py` calls `open_run_lease` without it. R026.3 omitted that only authenticated callers need a session id. Closed by: ARBORA-IDENTITY-R029.4 and ARBORA-IDENTITY-R026.3
- R-12: Every Refuses code across all rows exists in the code; `BEARER_DUPLICATE_HEADER` and the `ANSWER_*` codes appear in no Refuses line. Closed by: ARBORA-IDENTITY-R017.6
