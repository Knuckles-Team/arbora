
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
- The action policy holds an action through `ActionPolicy._hold` (`arbora/access/action_policy.py:1105`) and files the approval through `queue_approval` (`arbora/access/action_policy.py:1265`), row `ARBORA-IDENTITY-R019.8`.
- The approval lease helpers live in `arbora/access/approval_leases.py`: `file_approval` (`:128`), the granted probe `granted_approval` (`:202`), `pending_approvals` (`:219`) and `decide_approval` (`:238`), row `ARBORA-IDENTITY-R019.8`.
- The granted probe on the policy is `ActionPolicy.granted_approval_id` (`arbora/access/action_policy.py:1236`), row `ARBORA-IDENTITY-R019.8`.
- The approval decisions run under the verified session scope `verified_approval_session` (`arbora/access/approval.py:52`), the decision door of the approval machine.
- The served fleet call handler is `handle_fleet_call` (`arbora/api/ops/fleet.py:609`); the `fleet.call` operation registers at `arbora/api/ops/fleet.py:796`, row `ARBORA-FLEET-R015`.
- The one invoke pipeline is `arbora/api/invoke/pipeline.py:1209`; the confirmation gate is `_confirmation_gate` (`arbora/api/invoke/pipeline.py:582`), row `ARBORA-OPS-R009`.
- The refusal code `APPROVAL_REQUIRED` exists at `arbora/api/errors.py:95` (HTTP 403, JSON-RPC -32003).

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
- Put the computer-use approval in the plan flow instead. Rejected: the plan flow confirms a plan preview; the action approval gates the concrete target-changing call, and the action policy already files `action.approval` leases (`ARBORA-IDENTITY-R019.8`).
- Add a second approval store for the computer-use actions. Rejected: every approval door decides the same control leases through one lease transition; a second store is a second authority.

## Computer-use action approvals (ARBORA-IDENTITY-R660)

The owner-approved computer-use feature needs approval gating for target-changing actions.
This family owns the approval state machine, so the rollup extends this family instead of
adding a new one. The connector family states the served tool and its approval marker; this
family states the gate.

The design reuses the existing machine end to end. The dispatch gate holds a target-changing
action through the `approval_required` tier of `ActionPolicy`. The hold files one
`action.approval` control lease through `file_approval` (`ARBORA-IDENTITY-R019.8`). The grant
binds the target session, the tool and the request digest. A retry dispatches only under a
consumed, unexpired lease of the same digest. The granted probe is
`ActionPolicy.granted_approval_id` (`arbora/access/action_policy.py:1236`). Without such a
lease the call refuses `APPROVAL_REQUIRED` (`arbora/api/errors.py:95`) before target contact.
The forwarded call carries the approval record that the connector's approval marker reads.
The decisions stay the existing ones: `approvals.decide` consumes the lease under the
verified session (`ARBORA-IDENTITY-R019.7`).

The rollup keeps one gate. The wiring row attaches the gate at `handle_fleet_call`
(`arbora/api/ops/fleet.py:609`), the one production call site every door reaches. The
hot-path row proves the gate reads the approval state once per dispatch. The gate adds no
further engine round trip.

The tier follows the target class. The default rule let every action run with a notice, because a
sandbox is the boundary. That reason does not hold for a computer that a person uses, so
`ARBORA-IDENTITY-R660.5` splits the rule. `ARBORA-IDENTITY-R660.6` gates the opening of a session.
Approval and consent stay two answers from two people: the owner's approver and the person at the
screen.

Cross-repo seams: the connector owns the approval marker and the consent prompt
(`CONN-SYSTEMS-MANAGER-COMPUTER-USE-R005`, `CONN-SYSTEMS-MANAGER-COMPUTER-USE-R014`). The loop
that waits for a held call is `MERISTEM-RUN-R022.4`.

## Review

- Author: the computer-use door lane and spec writer group hosts.
- Reviewer: independent review lane (spec-red-team), review before merge.
- R-1: The rows gated every action while the default policy let every action run. Closed by: ARBORA-IDENTITY-R660.5
- R-2: No row said who approves the opening of a session. Closed by: ARBORA-IDENTITY-R660.6
