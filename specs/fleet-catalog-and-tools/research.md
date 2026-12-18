# ARBORA-FLEET — Research

## When a capability earns a dedicated tool (ARBORA-FLEET-R092.6)

- Unknown: whether the generic `op` plus `params` path is hard enough for a small model that some families need their own tool.
- Finding: the generic path has three places where a small model guesses: the op id, the nesting of `params`, and the preview then resubmit step. Rows `ARBORA-FLEET-R092.1` to `.5` remove each guess with a copyable example, a fix-naming refusal, ranked candidates and a stated resubmit call. A dedicated tool adds a surface that every client must load into a small context, so it has a standing cost.
- Decision: add a dedicated tool for a family only when its first-try pass rate stays below 0.80 on the reference profile in two consecutive recorded runs after the usability rows are delivered, and the dominant failure kind is not a capability that does not exist. The threshold is the knob `dedicated_tool_threshold`.
- Decision: the first-try gate threshold for a release is 0.90 on the reference profile; the gate row `PIPE-GATES-R107` owns it and its research entry gives the reasoning.

## R093.2 carries no exemption list

The first cut of the coverage check allowed a closed exemption file. A file of exemptions only
grows: each new family is the cheapest to exempt and the suite stops measuring it. Every
family now needs a task, and the refusal names the file and the shape to add, so covering a
new family is one data entry.

## R092.5 names the file that registers the tools

The row named a registration module that does not exist. The six intent tools are built by
`make_verb` and attached by `arbora/mcp_server/registration.py`, so the caller chain now names
that file. The descriptions are data in one module that `make_verb` reads.

## R101 external servers: authority follows proof

Findings behind the two server classes.

- A class never relaxes a check. A failed check never moves a server to another class. A connector with stale release evidence stays refused with its exact code and cannot be admitted as external (`SERVER_CLASS_CONFLICT`).
- A server's own tool annotations are claims. They are kept for display only. The approved effect decides, and it defaults to write.
- A write tool needs the person's approval for each call unless the operator listed it. Enforcing this in the effect pipeline alone leaves the direct paths open. Each direct path therefore refuses on its own, and one test fails if the list is ignored.
- Skills, prompts and instructions of an external server are text from an untrusted party. They are never composed into a system prompt or an always-on set. The digest covers the instructions, so a change returns the server to pending.
- A literal secret in the seed file is refused. Dropping it silently hid the cause. The row and the log now name the variable and the reference form, never the value.
- A stdio command of an external server runs with the rights of arbora's process. The closed environment limits what it inherits and nothing more. A sandbox row is planned.
- Medulla 3.3.5 has no `DeregisterServer` and no typed record for class, auth, host or command. The registry therefore uses a generic node with a tombstone.

## R130 and R131: a person lifecycle and a song list as governed runs

Decisions behind the rows.

- Both runs reuse the use-case run gate (`ARBORA-FLEET-R100.1`), the plan lease (`ARBORA-OPS-R901`) and the capability binding (`ARBORA-FLEET-R121`, `R126`). No new approval or scheduling mechanism is added; the new code is two small machines per run and the profile and grammar data.
- Governed action. The parked rows `ARBORA-OPS-R997` to `R997.6` (branch `spec/governed-actions`) define one record for every governed behaviour. When they land, a lifecycle run becomes an instance: kinds `person.onboard` and `person.offboard`, effect class `access_grant`, revocable, approver rule `proposer_confirm` today. The sole operator may approve with the declared self-approval `console_reauth` (fresh second factor, never for an agent or a delegated token). The rows here do not depend on them, so they stay valid before and after.
- Order is identity, credentials, services, edge access, verify. A person cannot reach a service before the identity exists, and edge access is last so a half-built account is never reachable from outside.
- Sign-in through the identity provider is the default. A local password is the exception, generated and written by the secrets provider and never read back; the person gets a link, not a password.
- A service whose account appears at first sign-in cannot be verified at once. `AwaitingFirstLogin` is a legal resting state that does not block `Done`; `lifecycle.status` finishes it later.
- Disable is the default offboarding. Delete needs its own destructive approval. A step that found its target already true is never undone by rollback.
- The song list keeps one matcher (the media connector's read tool) and one album resolver (the music manager connector's). A second matcher in arbora would drift.
- A scheduled tick never executes. It advances reads and shows the previews that wait, so a standing job cannot spend an approval nobody gave.

### Connector capability table

| Step | Capability class | Tool or tool family | Connector row |
|---|---|---|---|
| P1 find, ensure, group add | `identity` | find user by email, ensure user, add to group | `CONN-KEYCLOAK-AGENT-CONNECTOR-IDENTITY-R007`, `R008`, `R010` |
| P2 generated secret | `secrets` | generated write to a new path, metadata list | `CONN-OPENBAO-MCP-DATA-PLATFORM-OPERATIONS-R001.1`, `R001.2` |
| P2 first-login or reset link | `identity` | execute-actions email | `CONN-KEYCLOAK-AGENT-CONNECTOR-IDENTITY-R012` |
| P3 source host account | `accounts` | federated create, add member | the source-host connector rows R009.1 to R009.4 |
| P3 media server account | `accounts` | ensure user, update policy | `CONN-JELLYFIN-MCP-R008`, `R009`, `R010` |
| P3 genealogy, fitness, recipes | `accounts` | ensure user or access by group | `CONN-GRAMPS-MCP-CONNECTOR-CONTENT-R021` to `R023`, `CONN-WGER-AGENT-CONNECTOR-CONTENT-R021`, `R022`, `CONN-MEALIE-MCP-CONNECTOR-CONTENT-R021` to `R024` |
| P4 edge grant and revoke | `edge_access` | policy include add and remove | `CONN-CLOUDFLARE-MCP-R018.1` to `R018.5` |
| P5 verify | all | the read tools of each | the find and read rows above |
| Songs: match | `media_library` | match tool | `CONN-JELLYFIN-MCP-R011` |
| Songs: request and progress | `music_acquisition` | album resolver, request album, progress | `CONN-ARR-MCP-SUITE-R015` to `R018` |
| Songs: playlist | `media_library` | ordered playlist reconcile | `CONN-JELLYFIN-MCP-R012` |
