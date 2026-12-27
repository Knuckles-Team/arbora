# Fleet gateway

`arbora.fleet` owns the in-process MCP fleet gateway: child lifecycle and
resilience, remote OAuth admission, bounded discovery and health probes,
collision-free tool prefixes, and per-session dynamic loading/unloading.
`MCPMultiplexer` is the native implementation in this repository.

The catalog boundary is `FleetCatalogReader`, which joins EG's live
`RegisterServer` rows with current `AgentComponent` records and checked
content. A serving composition passes that reader to `attach_fleet_loader()`.
The reader refuses reads without a checked snapshot.

## The servers of a deployment

`mcp_config.json` names the servers of a deployment, and Arbora serves each one
as soon as its handshake succeeds. This needs no engine content, so it also works
on an empty store.

- Arbora first reads which servers are switched off. It contacts no server before
  that. If the engine does not answer, `/health/ready` names the fault, and Arbora
  tries again.
- All handshakes then start at once, at most 32 at the same time. A server that is
  dead or slow holds up no other one, and Arbora asks it again until it answers.
- Arbora proves the release of a connector after it serves it. A proven connector names
  a release that Arbora knows. This does not verify the code that runs. Until then the connector
  is marked `unproven` in the list, in `fleet.status` and in the audit log, and its pack
  is not imported. Its tools run with the effect they declare. If an earlier release was
  proven, the stricter effect counts until the new one is proven too.
- A release that does not fit its record takes the connector out. The list names it with
  the reason, and `arbora_fleet_fault{source="release_failed"}` is 1. Repair the
  connector, then use `fleet.server.enable`. After a restart Arbora serves it again with
  the effects it declares, until the check has run once more.
- A proof that Arbora can not make yet, for example because the package index does not
  answer, is tried again. The connector stays served.
- A missing release record, a refused pack or a failed projection is a note in
  `fleet.status`. The tools stay callable. Only the features that read the pack wait
  for it.
- Arbora sends its own login to a server inside the cluster or the own network. An
  address outside is an external server and gets no login. Write
  `"kind": "connector"` or `"kind": "external"` in the entry to decide it yourself.
- Change a configured server in the file. `fleet.server.disable`, `.enable` and
  `.remove` work at run time and stay in force after a restart. `.enable` also brings
  back a removed server of the file.
- To take a server out, delete its entry from the file and restart Arbora. It is then not
  served, not contacted and not started. `fleet.status` lists it under
  `removed_from_configuration` until you use `fleet.server.remove`. To take it out
  without a restart, use `fleet.server.disable` or `fleet.server.remove`.
- A file that is missing, unreadable or without a usable entry removes nothing. The
  recorded servers stay, and `fleet.status` shows the fault `fleet_file`. To take out the
  last server of the file, use `fleet.server.remove`.
- Arbora records what an external server serves first. A tool that changes later is
  held until an operator approves it. The other tools stay callable.
- A server that somebody adds at run time with `fleet.server.register`, and that is
  not in the file, stays pending until an operator admits it.

## Served-loop ownership

The FastMCP server owns the only live multiplexer event loop. The colocated
Overstory runs on its own ASGI loop, so its Arbora-native inventory, call,
and resource helpers submit asynchronous operations through
`arbora.fleet.shared_multiplexer.run_on_served_multiplexer`. The submitted
coroutine is created as a task on the serving loop with the caller's checked
context; the WebUI awaits the concurrent completion and never blocks a thread
on `Future.result()`. Raw multiplexer access from a foreign loop fails closed.

<ol class="site-flow" aria-label="Fleet serving-loop ownership">
  <li class="site-flow__step"><span class="site-flow__title">Own the loop</span><span class="site-flow__body">FastMCP owns the serving loop and the only live multiplexer.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Submit safely</span><span class="site-flow__body">Overstory submits asynchronous work through the served binding.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Read one snapshot</span><span class="site-flow__body">The multiplexer consumes one checked four-family catalog generation.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Project the fleet</span><span class="site-flow__body">Tools, resources, templates, and prompts remain generation-consistent.</span></li>
</ol>

Catalog reconciliation requires the durable writer to acknowledge the
candidate's exact `catalog_generation` and `snapshot_digest` before atomic
publication. The generic MCP resource/template durability operation is absent
from the current engine contract, so refresh returns the typed
`reingestion-unreconciled` failure. It does not claim convergence or maintain
a second process-local durability store.

The gateway dashboard and Langfuse deployment doctor are consumers of this
same served authority. Widget calls discover the child's admitted schema before
delegation. The doctor proves `langfuse_observability` posture and a bounded
trace read through the child MCP tool. The release canary independently checks
the catalog declaration, launcher, and advertised tool; none of these paths
imports a connector package. Langfuse reads do not trigger a Arbora-owned
knowledge-graph ingestion side effect: durable source ingestion belongs to
scion-sdk and the medulla contract.

## Servers that run as a local command

An MCP server with the transport `stdio` runs as a process with the rights of
Arbora. So Arbora starts only a command that somebody allowed:

- **An entry of `mcp_config.json`.** The entry is the approval of exactly this
  command with its arguments and environment, while only the operator can write the file:
  - Where people sign in over the network, the file is on a read-only mount, or it and its
    folder belong to root and Arbora has no write right on them.
  - Where you use Arbora alone, over stdio or without a sign-in, a file of your own account
    counts too, if nobody else can write it. An agent under your account can write it as
    well. So Arbora remembers which entries it had at the very first start. It names each
    entry that is new or changed after that in its log and in `fleet.servers` as
    `ENTRY_NOT_CONFIRMED`, and uses it only after you confirmed it on Arbora's own page.

  Otherwise the commands of the file do not start. If somebody else than your account can
  write it, its remote servers are also called without Arbora's login and without a
  declared header. Correct the rights and restart Arbora.
- **The bare command of an installed connector whose pack is admitted.** With an argument,
  an environment entry or a login it needs one of the other two ways, because a pack says
  nothing about these. `fleet.servers` shows the entry to add, without values.
- **A server that came another way**, for example from an operation, the console, an
  agent or a catalog. An administrator approves exactly this command in the console with
  `fleet.server.approve_endpoint`. `fleet.servers` shows the text to check and
  the call to use. Any change of the command, its arguments or its environment
  needs a new approval. A command of `docker`, `podman` or `nerdctl` must name its image
  by digest (`name@sha256:...`); with a tag alone the approval is refused as
  `IMAGE_NOT_PINNED`. This helps the person who reads and is no barrier: Arbora does not
  see a container that a wrapper such as `sh -c` starts. The engine must protect the server records, because a stored
  approval proves nothing without that. Arbora asks the administrator to sign in
  again for exactly this approval, on its own page; a second factor of the last 15 minutes
  counts too. A run or a bypass approves no command. Without a sign-in nobody is known as an
  administrator, so only the entries of the file count.

The file is `mcp_config.json` in Arbora's configuration folder, or the one that
`ARBORA_MCP_CONFIG_FILE` names. In a container, name a file on a read-only mount, so that
no tool can change it. Arbora does not start when the setting names a file that it can not
read. Without the setting it starts also without a file.

On a read-only mount Arbora can not see who writes the file outside the container. Whoever
can write it on the host approves commands for Arbora. So give only the operator the write
right there, and do not mount its folder writable into Arbora or into a sandbox. A write
right for the group or for others blocks the commands of the file.

Every program that runs with the account of Arbora can write the file too. Do not give an
agent a shell or a file tool with this account outside a sandbox. The command
`arbora plugin connector add` writes the command of a registered connector into the file
in this way; where you use Arbora alone, confirm it on the page afterwards.

An installation that serves people over the network with a sign-in starts only the
commands of installed connectors that `mcp_config.json` names. Set
`MCP_STDIO_PROHIBITED=false` to allow other commands there, such as `npx`, `uvx` or a
shell. With `true`, no Arbora process starts a command. `fleet.servers` names the reason
and says what to do.

A pending remote server is probed without its declared credential and only on
public addresses. It needs the same approval before Arbora uses a credential or
a private address.

## Composition invariants

The MCP composition owns `attach_fleet_loader`, installs the gateway
application port, and binds the returned multiplexer through
`arbora.fleet.shared_multiplexer`. REST and WebUI consumers therefore observe
the same lifecycle, health, OAuth, and discovery state. Co-services use only
the asynchronous submission API.

The Medulla-backed catalog reader and durable resource/template reconciliation are
explicit capability gates. Without their generated engine contracts, the
affected refresh path returns a typed failure and does not fall back to a
static catalog or process-local durability. See [Capability status](status.md).

## Approvals that a connector checks

A call of a destructive tool needs the approval of a person. arbora uses the approval up
before the call leaves. The connector then checks it once more:

1. arbora sends a proof with the call. The proof is bound to the plan, the connector, the
   tool, the arguments and the caller.
2. The connector posts the proof to `/ops/approvals.redeem`, with the token of its own
   workload.
3. arbora answers once, with the approver and the person. A second redemption, an unknown
   proof and a proof of another connector get the same refusal.

A proof ends with its call, and a restart of arbora voids every open proof. The chart gives
each connector its identity with `connectorApprovals`; see `values.yaml`. A connector
without an identity gets only the reference of the used up approval.

## Which calls ask a person

One approval covers one call with exactly its arguments, and is used once.

- A tool that destroys or administers, or that does not say whether it destroys, needs an
  approval. An approval rule for the tool or for `fleet.call` says who approves. Without a
  rule one person with the role `operator` does, within 24 hours.
- A tool with a `confirm` argument asks too, whatever it says about itself. So does each
  call that brings `confirm=true`, `approved`, `approval_ref` or a similar word: it is no
  approval. A tool that has no such argument refuses the call by its name. Arbora adds
  `confirm` itself once the call is approved.
- A writing tool of an external server asks in the same way, unless its admission lists the
  tool as unattended.
- `FLEET_ALWAYS_ASK` names servers that administer access, secrets or hosts, for example
  `{"secret-store": "all", "hosts": "changes"}`. `all` asks for each call, reads too.
  `changes` asks for each call that the tool does not declare as a read. No approval rule
  lifts the question. The names are those that `fleet.servers` shows; a name that is not
  there protects nothing.
- Name the servers that hold secrets in this setting, and switch off their tools that return
  a secret. An assistant signed in with your login has your rights, also for these servers.
- Write `holds_secrets: true` in the entry of a server that holds secrets when agents may
  use it. The events of a run, its answer and the log then show the tool, the state and
  that this system holds secrets, and no value. `fleet.status` names under
  `unmarked_secret_systems` the servers that change credentials and have no mark.
- A server set to `all` answers only a call that a person makes directly. Agent runs, plans,
  programs, tool tasks and the sources that arbora reads by itself get `POLICY_DENIED` with
  the reason `direct_call_required`. Set a server that arbora reads as a source to `changes`.
- A call that pays asks a person each time: a signed-in one, with a second factor. The
  bypass never covers it, and without sign-in it is refused. An order and a transfer of
  funds stay refused; arbora carries out none in this version.
- Nobody can approve a payment of which a value is hidden, whoever decides. The connector
  has to declare which arguments are secret, and only a credential such as `api_key` may be
  one. The refusal names the hidden argument.
- At a payment system every call that is no read counts as a payment. arbora knows such a
  server by what it declares and by its known tools for orders and transfers. Name one that
  declares nothing in `FLEET_PAYMENT_SERVERS`, for example `["shop-billing"]`. A tool there
  runs as an ordinary write only when the connector states that it costs nothing. A name
  that belongs to no server guards nothing: look for it under
  `unregistered_payment_servers` in `fleet.status`.
- Beside a tool for money, a tool for anything (a raw request, a document of any kind)
  counts as a payment when its arguments name one or do not say what the call does.
- A document in ERPNext counts as a payment unless it is an address, a contact, a customer,
  an event, a lead, a note or a to-do.
- Any other write counts as a payment when its arguments hold an IBAN, or an amount together
  with its currency. Reviewed bookkeeping tools of the released connectors are excepted, for
  example an entry in a household book or the value of a sales opportunity: they pay nothing.
- A raw request, a query language or a command asks each time unless the tool only reads. A shell, code
  and a browser never count as reading.

arbora does not keep what a connector answers. The answer goes to the caller once. The same
call with the same plan or key does not run again; it answers `already_done: true` and that
the result is not kept. Read the present state from the system instead.

The approver reads the server, the tool and the names of all arguments. When the connector
does not declare its secret arguments, the approver reads only the values that the tool's
schema fixes (a choice, a constant, a yes or no), and the item says that the target is not
shown.

## Rules for actions that arbora takes itself

The rules of a deployment are in the file that `ACTION_POLICY_PATH` names, YAML or JSON with
the keys `rules` and `defaults`. Without the setting the shipped defaults apply. While the
file is missing or cannot be read, each action that needs a decision waits, and the refusal
names the setting. A rule in it with an unknown tier or a refused end asks a person, and the
log names it.

A store can hold rules of its own, which decide first. No operation writes one. While these
rules cannot be read, each action that needs a decision waits. A damaged one holds only what
it names, and the health check `action_rules` names it by its id. A person with the role
`operator` reads the rules with `policy.action_rules.list` and removes one with
`policy.action_rules.remove`; `effect` is the text that the list shows for the rule. The
removed rule stays in the store as a record.

## Who uses a connector, and who reads what it brings in

Arbora calls most servers with one login, so the server can not tell your people apart.
Arbora therefore asks two lists: the **readers** of the server and its **writers**. They hold
for each call, for what `find` offers, for prompts and resources, and in agent runs. Without a
list only the administrators may use the server. Where it uses the own login of one person
(`credential_owner`), only that person may.

A writer may also read. An entry is `usr:<id>` with the unchangeable id of a person and never a
name, `group:<id>`, `idm:<role>`, or `everybody` alone in its list. If one of the two lists is
missing, that one stays with the administrators. An empty list and an entry of another form are
refused, in the fleet file at the start, with the entry that is wrong. `everybody` among the
writers switches off no approval: a change that asks a person still asks.

After an upgrade nobody has chosen these lists yet. `fleet.status` shows them to an
administrator under `source_readers`, with `nobody_chose`. Open each server for a group:

- on a running Arbora with `fleet.server.set_readers`: `readers` and `replaces`, and for
  changes also `writers` and `replaces_writers`;
- or in the entry of the fleet file with `readers` and `writers`. These are then the last word,
  and the operation refuses.

A server where each person signs in with their own account has no lists. Neither has an
installation without sign-in, because only one person uses it.

Records that a connector sends without an access list get the readers of the server: the
person whose own login it uses, otherwise the administrators.
`fleet.server.set_readers` changes that for each call and for the records sent from then on. A server
that uses a person's own login is opened by that person alone,
also when that person is an administrator and another administrator asks; for a server from the fleet file the caller needs `fleet:control`. A reader
is `idm:<role>`, `group:<id>` or `usr:<id>`; `everybody` alone opens the server to everybody
who signs in. The answer gives the calls that send the older records again.

## Whose system a server works at

A read sends words away too, for example the words of a search. So each server has a mark:
`own`, `outside` or `unknown`. `fleet.servers` shows it under `system`, with the reason.

- `own`: the connector works only with an address, an instance, a workspace or a tenant of
  yours, so your data is there already. A read there asks nobody.
- `outside`: the connector declares that it searches or reads the open web.
- `unknown`: nothing says it, or the connector only needs an account at a provider. Arbora
  treats it as an outside system.

In a coding session, a read at an outside system asks the person first. They can allow the
reads at this one connector until the session ends. A call that names an address asks each
time, at an own system too, also when the address stands inside a query. An address at one
of your own systems does not count. A tool that runs commands asks each time.

`fleet.server.set_system` sets another mark, with the scope `fleet:control`. `replaces` is
the mark of now, and `declared` takes back what you set. The mark ends when the server gets
another address.

## Register a server on a running arbora

`fleet.server.register` adds a server, and `fleet.server.update` changes one. Both need
the scope `fleet:control`, and both are a person's own act: the request comes over a client
that `AUTH_APPROVAL_CLIENTS` names, or in a session with a fresh second factor. Without
either, the call refuses `POLICY_DENIED` with the reason `approval_client_unknown`. Only a
direct request counts, not one over MCP or inside another operation.

The same holds for policies and their review, for accepting a proposal of the evolution, of
the development or of the curation, and for applying a drift repair, also when somebody
calls the engine method (`eg.*`) for it. Two acts are not guarded this way: an agent that
works under a person's login and holds the scope can promote a skill tier
(`skills:review`) and ship a harness edit (`harness:edit`). Give these scopes only to
people whose agents may do that.

Name only a client that signs in people through a browser. A client in that list approves
for every person whose token it holds, so an automation client never belongs there. An
automated setup registers its servers in `mcp_config.json` before the start.

Without sign-in (`ARBORA_AUTH_MODE=none`) the person at this computer carries out these
operations on arbora's own page. A call over MCP, from a program with the local secret or
from inside an agent run is refused with the reason `local_page_required`. This tells the
page from an assistant that uses arbora. It does not stop a program that runs under your
account on this computer, because such a program can open the page as you can. With sign-in,
a single person without a second factor can not approve over the interface while the list is
empty.

Nobody states in a decision record who approved it: arbora refuses a commit that carries an
approval, and `decide.recommendation.approve` names the person who calls it. An engine method
that carries other engine methods inside takes ordinary calls only.

- **Login.** arbora's login is sent only to addresses that the deployment declares. The
  declaration is the `url` of an entry under `mcpServers` in `mcp_config.json`. Scheme,
  host, port and path must be the same. A server at any other address is called without
  arbora's login. If it asks for one, the call fails with
  `SERVICE_ADDRESS_UNDECLARED`, and `fleet.servers` shows `service_credential: not_sent`.
  arbora reads the file in its configuration directory (`ARBORA_CONFIG_DIR`), or the one
  that `ARBORA_MCP_CONFIG_FILE` names. An address with a `${NAME}` part never
  matches. An entry whose path is `/sse` directly under the host counts for every path
  of that host.
- **Secrets.** A header reference, an environment reference and a login provider are
  taken only from the same file: the entry with the same address, or with the same
  command and arguments, must hold them. Another registration is refused with
  `REGISTRATION_INVALID`, or with `SIGN_IN_BEFORE_ADMISSION` for a login provider. A pending server is called without its header, so a server
  that asks for the header even for its tool list cannot be approved in this version.
  arbora's own client secret, the engine secret and arbora's signing keys are never sent.
- **Rights.** Whoever holds the scope `fleet:control` decides which servers arbora
  uses. A server that is registered with a command does not start before an
  administrator approved the command with `fleet.server.approve_endpoint`, which needs
  the scope `mcp:admin` too.

## The fields of a server in mcp_config.json

Arbora takes these fields and no others. An unknown field, or a value of the wrong kind,
stops this one server; the log and `fleet.status` name the server and the field.

| Field | Meaning |
|---|---|
| `url`, `transport` or `type`, `allowed_private_hosts` | The address of a server on the network. |
| `command`, `args`, `env` | The program that arbora starts. |
| `headers`, `oauth_provider` | How arbora signs in: one header with a reference to a secret, or each person's own account. |
| `listener_key_ref`, `voucher_key_ref` | The settings with the keys that the server and arbora share. |
| `kind`, `package`, `disabled` | `connector` or `external`, the package of a connector, and `true` to switch the server off. |
| `enabledTools`, `disabledTools` | Names or patterns. A tool that is switched off is in no list and can not be called. |
| `required_scopes` | The scopes that a caller needs for every tool of the server. |
| `requires_actor`, `client_id`, `forward_credential`, `credential_grant`, `credential_owner` | What a connector gets of the person who calls. |
| `timeout`, `initialization_timeout`, `probe_timeout`, `call_timeout`, `queue_timeout` | Limits in seconds. |
| `max_concurrency`, `pool_size`, `breaker_threshold` | Limits of the connection. |
| `holds_secrets` | `true` for a server that holds secrets, such as a secret store: records show its calls without any value. |
| `readers`, `writers` | Who reads and who changes something at a server that Arbora calls with one login. |
| `tls_profile`, `tls_profile_ref`, `prefix` | The TLS profile, and the prefix of the tool names. |

## A server that asks for a person's own account

Some servers take no key of the deployment: each person signs in at the provider of the
server. Write the provider beside the address in `mcp_config.json`:

```json
{
  "mcpServers": {
    "notes": {
      "url": "https://notes.example/mcp",
      "oauth_provider": {
        "provider_id": "notes",
        "resource_url": "https://notes.example/mcp",
        "dynamic_client_registration": true
      }
    }
  }
}
```

A provider that takes no registration of its own accord needs a `client_id` in the place of
`dynamic_client_registration`. Register the client there as a public client with PKCE and
this address to come back to: the address of arbora's web interface, followed by
`/auth/connect/callback/` and the SHA-256 of the provider's `issuer`, exactly as its metadata
writes it. Each provider has its own address, so a code tells whose it is:

```bash
printf '%s' 'https://login.example' | sha256sum | cut -d' ' -f1
```

`resource_url` is the `url` of the server. Name the rights that arbora should ask for in
`scopes`; without it the provider decides, and the page shows what it allowed.

- **Connect.** A call without an account is refused with "sign-in to notes needed" and the
  address of the page. Without sign-in at arbora, `arbora open --connect notes` shows it.
  Nothing waits for you: connect the account and make the call again.
- **Whose account.** The token belongs to the person who connected it, and calls of
  others never use it. Without sign-in at arbora it belongs to the person at this computer,
  and only the page on this computer can connect it. A program that holds the local secret
  counts as you and can call with the account, on an open listener also from another machine.
- **Renewal.** Arbora renews the token by itself. When the provider refuses that, the next
  call asks you to sign in again. When the provider does not answer, the account stays.
- **Disconnect.** The same page ends the connection. Arbora deletes the token and tells the
  provider, if the provider offers that. The page says when it could not, and when the
  secret store did not remove the former versions of the token.

**Its tools.** Such a server tells its tools only to a person with an account. Until an
administrator confirms them, each call of a tool asks the person who makes it. To confirm
them, connect your account, call `fleet.catalog.refresh` for the server, and send the call
that the answer shows under `admit`. Name only the tools that everybody should see: their
names, descriptions and parameters then become visible to everybody who may use the server,
and agents find them. Each person still needs an own account to call them. When the server
changes the definition of a tool, that tool asks again. Prompts and resources stay with the
person who asked for them.

A server like this comes in through `mcp_config.json`. `fleet.server.register` keeps it
pending, because no account is used at an address that nobody has approved.

**Where the token lies.** With `SECRETS_VAULT_URL` it lies in that secret store, in every
mode. People who sign in at arbora need such a store; without one no account can be
connected. Without sign-in and without a store it lies in the file `connected-accounts` of
arbora's data directory, in the folder `access`, sealed with the key in
`connected-accounts.key`. A program that runs as your user can read both files, as it can
read the local secret. A backup that should keep the accounts needs both files, and whoever
has both can use the accounts. Without them you connect the accounts again.

`onboard-fleet` can not read such a server, because arbora has no account there. It names the
server under `read_only_by_a_person` and does not fail for it.
