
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
