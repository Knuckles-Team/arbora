
## R032 names the real forwarding paths and the two credential models

The served `fleet.call` reaches a connector through the gateway and the child transport. A child is
called under exactly one of two models: the service credential of Arbora itself (the default, and the
only model a child has without further declaration), or the audience-bound credential of the verified
caller (a child that declares `forward_credential: true`). The caller's raw token is forwarded under
neither. The served proof enters the registry `invoke` for `fleet.call` and drives the real child
transport over fixture children, so the opt-in is proven against both models. The direct
`call_fleet_tool` path, used by tools that call a delegate by name, always carries the credential or
refuses before any network I/O.
