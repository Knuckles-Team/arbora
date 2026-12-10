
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
- The operation API answers a tokenless request with a bare `Bearer` challenge: `arbora/api/http/routes.py:54`.
- The operation API is mounted at `/api/v1`: `arbora/mcp_server/hosted_invocation.py:124`.
- The sign-in scopes come from one list: `arbora/identity/ports.py:19`, row `ARBORA-IDENTITY-R030.4.8`.
- The phone app reads the issuer from a setting because the door publishes no document for its operation API (consumer row `UNDERSTORY-ACCESS-R001`).

## Assumptions

- A-1: The operation API is its own protected resource, distinct from the MCP endpoint. Status: decided D-1. Decision: `ARBORA-IDENTITY-R030.3.1` publishes a second document for the resource `<public base URL>/api/v1`, as RFC 9728 places it under the resource path.
- A-2: The metadata needs no new configuration. Status: resolved-by-fact `arbora/mcp_server/backing/server_auth.py:181`. Decision: the row reads the public base URL and issuer values the MCP metadata already reads.

## Gap sweep

- crud: n/a: the row serves one read-only document
- consumers: ARBORA-IDENTITY-R030.3.1
- config: n/a: the row reuses the public base URL and issuer settings
- docs: n/a: the contract documents the document shape
- observability: n/a: the route is a static public read
- security-privacy: ARBORA-IDENTITY-R030.3.1
- performance: n/a: one small cacheable document
- deploy: ARBORA-IDENTITY-R030.3.1
- non-goals: n/a: dynamic client registration stays with ARBORA-IDENTITY-R030.4.4

## Contradictions

- same-repo: none found against `ARBORA-IDENTITY-R030.3`, which keeps the MCP document
- cross-repo-index: none found; the consumer row is `UNDERSTORY-ACCESS-R001`
- constitution: none found
- ecosystem-boundaries: none found; the door owns admission and its metadata

## Alternatives

- Point the phone app at the MCP document. Rejected: that document names the MCP resource, so a client that checks the resource field against `/api/v1` refuses it.
- An arbora-specific discovery operation. Rejected: RFC 9728 is the standard document clients already read.
