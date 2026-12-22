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
  command with its arguments and environment. This holds while the file and its folder
  belong to root or to the account that runs Arbora, and nobody else can write them. On a
  read-only mount the owner may be somebody else. Otherwise the commands of the file do
  not start, and its remote servers are called without Arbora's login and without a
  declared header. Correct the rights and restart Arbora, for example with
  `chmod 600 mcp_config.json`.
- **A server that came another way**, for example from an operation, the console, an
  agent or a catalog. An administrator approves exactly this command in the console with
  `fleet.server.approve_endpoint`. `fleet.servers` shows the text to check and
  the call to use. Any change of the command, its arguments or its environment
  needs a new approval. A command of `docker`, `podman` or `nerdctl` must name its image
  by digest (`name@sha256:...`); with a tag alone the approval is refused as
  `IMAGE_NOT_PINNED`. This helps the person who reads and is no barrier: Arbora does not
  see a container that a wrapper such as `sh -c` starts. The engine must protect the server records, because a stored
  approval proves nothing without that. The administrator must have confirmed a second
  factor in the last 15 minutes, on Arbora's own page. Without a second factor only the
  entries of the file count.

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
in this way.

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

## Register a server on a running arbora

`fleet.server.register` adds a server, and `fleet.server.update` changes one. Both need
the scope `fleet:control`.

- **Login.** arbora's login is sent only to addresses that the deployment declares. The
  declaration is the `url` of an entry under `mcpServers` in `mcp_config.json`. Scheme,
  host, port and path must be the same. A server at any other address is called without
  arbora's login. If it asks for one, the call fails with
  `SERVICE_ADDRESS_UNDECLARED`, and `fleet.servers` shows `service_credential: not_sent`.
  arbora reads the file in its configuration directory (`ARBORA_CONFIG_DIR`). The
  setting `MCP_CONFIG` does not count here. An address with a `${NAME}` part never
  matches. An entry whose path is `/sse` directly under the host counts for every path
  of that host.
- **Secrets.** A header reference, an environment reference and a login provider are
  taken only from the same file: the entry with the same address, or with the same
  command and arguments, must hold them. Another registration is refused with
  `REGISTRATION_INVALID`. A pending server is called without its header, so a server
  that asks for the header even for its tool list cannot be approved in this version.
  arbora's own client secret, the engine secret and arbora's signing keys are never sent.
- **Rights.** Whoever holds the scope `fleet:control` decides which servers arbora
  uses. A server that is registered with a command does not start before an
  administrator approved the command with `fleet.server.approve_endpoint`, which needs
  the scope `mcp:admin` too.
