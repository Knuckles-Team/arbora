# Deployment and configuration

Arbora ships a local MCP server, an authenticated HTTP transport, configuration
and diagnostic tools, and guarded production operations. Choose a profile,
validate it, and run the release canary before changing live traffic.

## Install

Arbora supports Python 3.12 through 3.14.

```bash
python -m pip install arbora
```

Add the optional Overstory host integration when the same process will serve
the UI:

```bash
python -m pip install "arbora[overstory]"
```

## Generate configuration

The configuration tool supports three deployment profiles:

| Profile | Intended use |
|---|---|
| `tiny` | Local evaluation and a minimal single-process environment |
| `single-node-prod` | A production host with externalized persistence and identity |
| `enterprise` | A managed multi-service deployment with production policy controls |

Generate and validate a profile:

```bash
setup-config generate --profile tiny
setup-config doctor --profile tiny
```

The default output follows the XDG configuration directories. Generated
configuration must contain secret references such as `vault://` or
`engine://__secrets__`; do not place plaintext credentials in configuration,
examples, command history, or source control.

Inspect the complete option reference without writing configuration:

```bash
setup-config reference
```

## Container and Kubernetes deployment

The source tree ships four deployment artifacts. Each consumes an
operator-built image that carries Arbora and the medulla engine
binary at matching releases, pinned by digest.

| Artifact | Use |
|---|---|
| `deploy/compose/local.yaml` | For one person on their own computer, without a sign-in: this one file, reachable from this computer only. `docker compose -f local.yaml exec arbora arbora open --print` shows the address of the page |
| `deploy/compose/compose.yaml` | One host with Docker Compose or Podman: a single Arbora service that supervises its engine, one data volume, ports published on loopback |
| `deploy/swarm/stack.yml` | Docker Swarm: the same single Arbora service as Compose, one replica with stop-first updates, pinned to the node that holds the data, secrets as Swarm secrets, overlay network |
| `deploy/helm/arbora` | Kubernetes: Arbora with its engine as a native sidecar (or child) in one pod, or a shared engine StatefulSet; namespaced RBAC, split API and web UI ingress, NetworkPolicy |

A new store needs a data key (`MEDULLA_ENCRYPTION_KEY`) before its first start:
media can not be stored without it, and a store can not get one later. Compose
makes one on the data volume, Swarm reads the secret `arbora_data_key` and the
chart the Secret named in `engine.dataKey.secretName`. Keep a copy of the key.

Validate before use:

```bash
docker compose -f deploy/compose/compose.yaml config --quiet
docker stack config -c deploy/swarm/stack.yml
helm lint deploy/helm/arbora --strict
helm template arbora deploy/helm/arbora --namespace <namespace> --values <values>
```

The engine store has exactly one writer: never scale the unified service, pod,
or Swarm service past one replica. The bundled operator skills `arbora-genesis`
(substrate) and `arbora-deployment` (installation, identity, verification) walk
through both the development (Compose) and production (Kubernetes/Helm)
profiles end to end, including the emergency administrator (`arbora-identity setup`), default
authorization policy, secrets backend selection, and first-boot verification.

### Your MCP servers in a container

Arbora reads the MCP servers that you name from `mcp_config.json`. A command in this file
starts with the rights of Arbora, so mount the file read-only:

- **Kubernetes:** `kubectl create secret generic arbora-mcp-config
  --from-file=mcp_config.json`, then set `arbora.mcpConfig.secretName`.
- **Docker Swarm:** create the config `arbora_mcp_config` and deploy with
  `deploy/swarm/stack.mcp.yml` beside `stack.yml`.
- **Docker Compose:** add `-f compose.mcp.yaml` to the command.

Each of them sets `ARBORA_MCP_CONFIG_FILE`. Arbora does not start when this setting names a
file that it can not read. Without the setting it starts also without such a file. If a
file already lies in the configuration folder on the data volume, copy its entries into
the new one first: Arbora then reads only the new one.

## Local sandbox

`arbora-sandbox up` starts a throwaway engine on a loopback port (`--port`, a
free port by default) and mints sandbox principals; `arbora-sandbox down` stops
it and deletes the store. The engine must be the version this package pins:
otherwise `up` refuses with `SANDBOX_ENGINE_VERSION_MISMATCH` and names both
versions.

`up` renders the sandbox environment first and refuses any non-loopback bind
with `SANDBOX_PRINCIPAL_NOT_LOOPBACK`. The serving process and the web UI
co-service both run in explicit no-auth mode, so the environment sets
`ARBORA_AUTH_MODE=none`, `WEBUI_AUTH_MODE=none`, `ENABLE_WEB_UI=true`,
`ARBORA_CONFIG_DIR` (a directory inside the sandbox state directory, so no
host configuration or credential reaches the sandbox),
`ARBORA_WEBUI_PORT` (`--webui-port`, 8080 by default) and
`GRAPH_SERVICE_ENDPOINTS` for the engine port. The web UI co-service is the
`webui` entry of the rendered `co_services`; its listener is its own loopback
port, never the serving process's port.

`up` also renders one action policy into the sandbox configuration directory
and names it with `ACTION_POLICY_PATH`. It authorizes the sandbox's own
start-up work unattended and audited: an import of each declared fixture
connector, the two digest-bound start-up publications of the serving process,
and nothing else. Every shipped hold stays — an action outside that set,
including a connector-pack import of an undeclared connector, still waits for
human approval.

Before any process starts, the bind plan checks the listeners of the engine, the
serving process, the web UI and each fixture connector. The sandbox reads no
setting that widens a bind; a plan that holds any address other than `127.0.0.1`
or `::1` refuses with `SANDBOX_NOT_LOOPBACK`, naming the listener and the address.

A sandbox run is an explicit state machine (`Idle`, `Starting`, `Running`,
`Driving`, `Stopping`, `Failed`) whose state file `sandbox-run.json` sits in the
sandbox state directory. `up` applies each event only after the work it names has
succeeded, and a failed start leaves the run `Failed`; `down` then stops what was
started. An event the state does not accept refuses with
`SANDBOX_TRANSITION_REFUSED`, naming the machine, the state and the event.
`down` on an idle run prints that nothing runs.

`up` also starts the serving process (`--serving-port`, a free loopback port by
default) in that environment, so the web UI co-service is live; it records the
process ID. `down` stops exactly the processes `up` started, then the engine,
and deletes the store.

`up` then starts the fixture fleet: one connector for each role of the city
coverage manifest (`mapping/coverage.json` of the arbora-city package), each on
a free loopback port chosen at start, served from the bundled fixture profile of
the connector SDK with no credential. It starts
them before the serving process, so the MCP config in the sandbox configuration
directory lists exactly them. After the serving process listens, `up` provisions
Arbora content, runs `arbora-production-ops onboard-fleet --sandbox`, and proves
the fleet covers the city: the SDK coverage check accepts the profiles,
`fleet.catalog.list` returns a tool for every profile, and each connector reports
`fixture_mode: true`. A profile that is missing, down or not in fixture mode
refuses with `SANDBOX_FLEET_INCOMPLETE`, naming it.

Last, `up` fetches `/apps/city` from the web UI co-service and requires a success
status and the city page shell. The demo flag of the city route is never set and
is removed from the environment of every process the sandbox starts, so the city
reads live data. Any other answer refuses with `SANDBOX_CITY_ROUTE_UNAVAILABLE`,
naming the status.

To try a connector SDK release that is not published yet, serve its wheel from a
package index on this machine and name it: `arbora-sandbox up --release-index
http://127.0.0.1:<port>/pypi`. The sandbox still records and verifies the release. The
address must be http on loopback; a deployment always reads the public index.

The summary then prints the city address and the sandbox
health (`mode: sandbox`, `fleet.fixture_only: true`) that the evaluation harness
reads before it runs a task.

Start and stop the sandbox with these two commands:

```bash
arbora-sandbox up
arbora-sandbox down
```

Semantic-content provisioning allows 3 runs per hour for each target. Each `up`
uses a fresh store with no provisioning history, so a repeat `up` never meets
the limit. When the limit is met, the refusal is `PROVISIONING_RATE_LIMITED`
with the limit, the window and the seconds until the next run.

## Engine admission

A served Arbora process and its engine must agree on one verified request
context. Print the exact settings for a deployment:

```bash
setup-config engine-admission --principal <process principal> \
  --audience <audience> --tenant <tenant> --policy-version <policy version> \
  --allowed-private-host <connector host>
```

The engine needs these settings:

| Engine setting | Value |
|---|---|
| `GRAPH_SERVICE_AUTH_SECRET` | The shared HMAC secret; Arbora reads the same value |
| `MEDULLA_AUDIENCE` | Equal to the Arbora `AUTH_JWT_AUDIENCE` |
| `MEDULLA_TENANT` | The tenant of the Arbora process token |
| `MEDULLA_POLICY_VERSION` | Equal to the Arbora `KG_POLICY_VERSION` |
| `MEDULLA_SIGNER_KEYS_JSON` | One signer: the Arbora process principal, with `may_grant_system` true |
| `MEDULLA_CONNECTOR_PACK_IMPORTERS` | `*=<the process principal>` (the verified agent id of the process identity) |

The importer is the process identity itself. An operator who prefers a separate importer may instead name an Agent identity that holds only the `pack-admin` role; Arbora then imports packs as that agent.

The Arbora process token must carry these roles: `kg:admin`,
`connector:catalog-attest`, `admin:connector-pack`, `agent:pack-control`,
`security:admin`, `mcp:discover`, `mcp:delegate`, `query:unified`,
`ingest:read`, `ingest:write`, `source:ingest`, `admin:backup` (for
`ops.backup`), `kv:shared:read`, `kv:shared:write` and the six that recording
and checking an approval needs: `node:read`, `node:write`, `kv:read`,
`kv:write`, `identity:read` and `observe:read`. Each one is named in the token;
`kg:admin` does not stand for them. Arbora checks these six when it starts. If
one is missing it does not start, and the message names the missing one and the
client that needs it.

On a fresh store, do these steps in order before the first serve:

1. Bootstrap the process principal as the engine system identity. The process
   signs as itself with the `security:bootstrap` scope.
2. Run `arbora-production-ops provision-semantic-content --served-url <MCP URL>`.
3. Run `arbora-production-ops onboard-fleet --served-url <MCP URL>`. A fleet
   connector's pack import needs an `ACTION_POLICY_PATH` rule that admits it.
   The default cap is three connectors in an hour. For a rollout, put a second rule
   before it with `"blast_radius": {"max_targets": 20, "window_s": 3600}` and an end,
   for example `"until": "2027-01-15T18:00:00+00:00"`. After the end the default
   cap decides again. A rule that lifts the cap without an end does not apply, so
   correct such a rule before you upgrade.

A fresh engine admits one principal only: the Arbora process principal. People are
created at their first sign-in, after `arbora-identity setup` has run once (see
[Identity](identity.md#sign-in-with-your-provider)). A service needs its own engine
identity registration before its requests pass engine authorization.

Arbora reaches a server on loopback or on a private address only when
`MCP_HTTP_ALLOWED_PRIVATE_HOSTS` or the entry of the server names its host. Any other host
needs https. Set it in the Arbora configuration when connectors run on this machine or on
private or cluster hosts. Otherwise arbora refuses the server with `ADDRESS_NOT_ALLOWED`:
at `fleet.server.register`, in the status of the server, and in the log of its start.
The same holds for an `https` host whose name leads to a private address, for example a
service name of a cluster. **Name every such host before you upgrade:** earlier versions
reached it without the setting. After a start, `address_refused` in `fleet.status` and one
line of the log name all servers that the setting shuts out.

The same rule holds for each other address that arbora calls for somebody:

| What arbora calls | Setting that names a private host |
|---|---|
| A connector, also when it is read at its registration, and a peer hub | `MCP_HTTP_ALLOWED_PRIVATE_HOSTS` |
| Notifications of agent runs, and memory webhooks | `A2A_PUSH_ALLOWED_PRIVATE_HOSTS` |
| The sign-in of a remote server that asks each person to sign in | `OIDC_HTTP_ALLOWED_PRIVATE_HOSTS` |

A file that somebody attaches to a chat message is read from a public address only, or from
your own chat server.

These connections do not go through a proxy, because the proxy would connect to an address
that arbora has not judged. A TLS profile that names one is refused with
`PROXY_NOT_ALLOWED`.

| Arbora setting | Value |
|---|---|
| `MCP_HTTP_ALLOWED_PRIVATE_HOSTS` | The exact connector hostnames, comma-separated or as a JSON list, for example `connector-a.example,connector-b.example` |

Pass each host with `--allowed-private-host` and `setup-config
engine-admission` prints the value under `arbora_config`. A connector entry
can also name its own host in `allowed_private_hosts`.

A connector that listens on a network port can demand a key of every caller. Start the
connector with the key in its setting `MCP_LISTENER_KEY`, and name the Arbora setting that
holds the same key in the connector's entry:

```json
{"mcpServers": {"my-connector": {
  "url": "http://127.0.0.1:8101/mcp",
  "listener_key_ref": "env://MY_CONNECTOR_LISTENER_KEY"
}}}
```

The reference can also be `vault://PATH` or `secret://NAME`. Arbora sends the key to this
address only. When the key is missing or wrong, only this connector is refused, and
`fleet.servers` says so. Correct the key: arbora notices a new value in a secret store within
a minute, or use `fleet.server.enable`. The key is no
sign-in: who may use the connector is decided as without it.

### Approved calls of a connector

A connector runs a tool that destroys something only with an approval that it can check.
There are three ways:

- Arbora starts the connector itself (`command`). There is nothing to set: arbora gives each
  process a new key at its start and signs each approved call with it.
- The connector listens on a port. Start it with a random key of 32 to 256 characters
  (`A-Z a-z 0-9 _ -`) in its setting `CONNECTOR_APPROVAL_VOUCHER_KEY`, and name the Arbora
  setting with the same key in the connector's entry as `voucher_key_ref`. Use another value
  than the listener key, and one key for each connector. When the connector calls itself by
  another name than its entry, set `CONNECTOR_APPROVAL_CONNECTOR` to the name of the entry.
  Run one process of the connector for each key. A process remembers itself which approvals it
  has used, so two processes with the same key could each run the same approved call once.
- The connector has an identity of its own (`connectorApprovals` of the chart). Then it asks
  arbora for each approval, and no key is needed.

While a person has the approval bypass on, arbora tells the connector that nobody looked at the
call. A connector with `CONNECTOR_APPROVAL_ACCEPT_STANDING=false` refuses that, and then a
person decides each call of this tool. After `CHILD_NOT_EXECUTED`, `INDETERMINATE` or
`TIMEOUT` a person decides the next call of this tool.

Whoever has the key can approve every call of this connector. Without any of the three the
connector refuses such a call, and arbora answers `CHILD_NOT_EXECUTED`: nothing was done.
`INDETERMINATE` means that arbora sent the call and got no readable answer. Look at the
target before you repeat it.

`tests/test_real_boot.py` runs these steps against a real engine.

## The key for reviewed calls

A call that a person reviews before it runs waits with sealed arguments. Arbora makes the
key for this once, at `arbora-identity setup` or at the first start, and keeps it with its
other keys: in the vault, or in a file that only arbora's user can read. A call that you
approved before a restart can still be sent afterwards. All arbora processes must read the
same vault or the same volume, or get the same setting:

| Arbora setting | Value |
|---|---|
| `ARBORA_REPLICAS` | How many arbora processes serve this installation. Default 1. |
| `ARBORA_PLAN_SEAL_KEY_HEX` | 64 hexadecimal digits, the same for every process. Only if you bring your own key. A malformed value stops the start. |

Make a key with `openssl rand -hex 32` and pass it as a secret.

## Explicit local anonymous mode

Authenticated serving remains the default. For an isolated local instance,
`ARBORA_AUTH_MODE=none` selects true tokenless admission, not a generated
bootstrap JWT. Use a matching EG provider/server with explicit anonymous-mode
support and a new anonymous store. An existing authenticated store is not
eligible. Install a matching anonymous-capable EG client and server before enabling this
mode. The existing minimum dependency still serves authenticated deployments;
older clients receive `AnonymousClientUnavailableError` with an upgrade
instruction rather than a fallback. Older engines are not silently downgraded. The native build must include
`graph,server,security,redb,query,cypher,epistemic,blob,shacl` for official
provisioning and serving. Cypher supports the action-policy ledger, while blob
and SHACL support semantic-pack projection. A missing capability is an error,
not permission to bypass its policy or schema verification.

```bash
# In separate terminals, using the same isolated configuration and loopback:
# Explicitly admit only the packs that arbora installs itself, not unrelated connectors.
export MEDULLA_CONNECTOR_PACK_IMPORTERS="arbora=anonymous,scion-sdk=anonymous,universal-skills=anonymous"
medulla-server --auth-mode none --tcp-only \
  --tcp-addr 127.0.0.1:19100 --persist-dir ./anonymous-store

export ARBORA_AUTH_MODE=none
export GRAPH_SERVICE_ENDPOINTS=tcp://127.0.0.1:19100
arbora-production-ops provision-semantic-content \
  --served-url http://127.0.0.1:18765/mcp
arbora-production-ops onboard-fleet \
  --served-url http://127.0.0.1:18765/mcp
arbora --transport streamable-http --host 127.0.0.1 --port 18765 --auth-type none
```

Do not configure JWT/OAuth credentials, engine signing secrets, static tokens,
or a reverse proxy for this mode. No account is needed, but a request must prove
that it comes from you: arbora writes a local secret for its serving port to a
file only your account can read. arbora's own clients send it, and
`arbora open` finds the running arbora and opens its page with a one-time code. It
shows the address only with `--print`, because who reads the address can decide as you. A request
without the secret or a page session is refused with `LOCAL_SECRET_REQUIRED`;
only the health checks, the code exchange and, on the page listener, the page and
the API description answer without it. A program, agent tool or locally started
connector that runs under your account can read the file and act as you. Do not
reuse this mode's engine folder for a later sign-in that names its tenant
`local`: approvals made without sign-in are kept under that tenant.

arbora listens on loopback only, unless a local (`tiny`, non-production) profile
names the accepted `Host` values in `ARBORA_AUTH_NONE_HOSTS`. A startup warning
and `X-Arbora-Auth-Mode: none` identify the instance. Changing modes requires a
new serving process and a separately provisioned store; settings reload cannot
change authority on live connections.

These parts do not work in this mode:

- A2A over HTTP with the secret is refused.
- The HTTP entry of a harness plugin and the plugin hooks send no secret and are
  answered with 401. Use the local (stdio) entry.

Requests retain `authenticated=False`, the fixed principal `anonymous`, and
tenant `local`. Only a request that proved itself with the secret or a page
session holds the scopes that decide approvals; stdio, background work and agent
runs never do. The mode does not create human, service, MFA, delegation, or
verified-credential evidence. Existing operation policies, approval requirements,
PLAN seals, audit/effect journaling, and schema admission still apply. The
non-secret importer mapping above is an explicit local-instance policy binding
for Arbora's own semantic pack. Omission or a different connector remains
refused. It is not an authentication token or a wildcard approval. External
services such as OAuth-protected connectors and delegated Trino do not become
credential-free merely because the local graph is anonymous.

## Local MCP transport

Use `stdio` when an MCP client launches Arbora as a child process:

```bash
arbora --transport stdio
```

Configure `arbora --transport stdio` using the client's
standard MCP server configuration format.

The examples below are checked against the code on every change:

```deployment-example
profile: tiny
transport: stdio
argv: arbora --transport stdio
probe: mcp-initialize
```

```deployment-example
profile: tiny
transport: streamable-http
argv: arbora --transport streamable-http --host 127.0.0.1 --port 18765 --auth-type none
probe: mcp-initialize
```

## Network transport

Serve the streamable HTTP transport on a private listener with a real token
verifier. This example uses the JWT boundary:

```bash
AUTH_JWT_AUDIENCE=arbora KG_POLICY_VERSION=baseline-v1 \
  arbora --transport streamable-http \
  --host 127.0.0.1 --port 8000 \
  --auth-type jwt \
  --token-jwks-uri https://identity.example/.well-known/jwks.json \
  --token-issuer https://identity.example/ \
  --token-audience arbora
```

Network serving is a security boundary. Configure validated identity, tenant
isolation, TLS, and the deployment's authorization policy before exposing the
listener beyond loopback. Arbora refuses network serving without a built
authentication provider and rejects required authority that is absent or
invalid.

## Validate a candidate

Validate a signed candidate and emit a deterministic dependency plan with:

```bash
setup-config release-plan candidate.json --trusted-digest 'sha256:<digest>' --profile prod
```

The digest selects the canonical unsigned JSON document; it cannot establish
trust. AU's configured
`CERT_EVIDENCE_VERIFIER_COMMAND` independently authenticates the signed document
before Arbora consumes it. The signature envelope follows AU's public
`verify_signed_evidence` contract, including algorithm, key ID, signature and
subject digest. Missing or failed verification blocks planning.

Candidate schema version 1 contains `candidate_id`, timezone-aware `created_at`,
`artifacts`, `stages`, and one Arbora `profiles` binding. Each artifact declares
its component ID, repository, full source revision, immutable digest, image or
wheel kind, exact API/schema contract identifiers, and public GitHub build
receipt. Each stage declares whether it is optional/enabled, its probe contract,
and predecessors with matching API/schema identifiers. Unknown fields,
duplicate IDs, missing enabled predecessors, incompatible contracts and cycles
are refused. Disabled optional stages are excluded from the plan. Ordering uses
declared edges with component-ID tie-breaking.

The profile binding pins both the profile file's SHA256 bytes and its Arbora
artifact digest. The existing profile loader validates that same material; its
release must be digest-pinned to the selected artifact. The output includes
manifest/profile digests, ordered artifact revisions and public receipts. It
reports `executed: false` and `acceptance: not_audited`: this command does not
apply artifacts, evaluate live readiness, perform rollback, or qualify a
release. Those remaining requirements are tracked by the
[dependency-ordered release specification](https://github.com/Knuckles-Team/arbora/tree/main/specs/dependency-ordered-release).

Run diagnostics against the resolved deployment configuration, then run the
bounded release canary in the candidate environment:

```bash
arbora-doctor
arbora-release-canary
```

The canary reports aggregate readiness probes and does not print paths,
credentials, identities, or graph contents. A failed canary is a release
failure, not a warning to suppress.

## Production operations

### Back up and restore

A restore is work on the host; no operation and no tool does it. A backup is made in one
of two ways. An administrator asks for it with `ops.backup` and confirms it by a new
sign-in on the console page. Or the host makes and tries it with a command. An engine of
your own needs a private folder in `MEDULLA_BACKUP_ROOT`; without one `ops.backup` answers
`engine_backup_folder_not_usable`.

The command `arbora-production-ops` talks to the running engine with the settings of
arbora: `GRAPH_SERVICE_ENDPOINTS`, `GRAPH_SERVICE_AUTH_SECRET`, `AUTH_JWT_AUDIENCE`,
`KG_POLICY_VERSION` and `MEDULLA_BIN`. Two more name who asks: `ARBORA_BACKUP_PRINCIPAL`
is the subject of arbora's own identity, and `ARBORA_BACKUP_TENANT` its tenant.

The engine writes each bundle into its own backup root, `MEDULLA_BACKUP_ROOT`. An engine
that arbora starts, and the chart, have this folder beside the store. For an engine of
your own, name a private folder that exists. Give the same folder to the command:

```bash
arbora-production-ops backup --archive-root "$MEDULLA_BACKUP_ROOT"
arbora-production-ops restore-validate \
  --archive-root "$MEDULLA_BACKUP_ROOT" --scratch-root /var/tmp/arbora-restore
```

The first command ends when the bundle is complete and prints its name. The engine is not
ready while it writes. The second one restores the newest bundle into an empty folder,
starts an engine of its own on it, asks that engine and removes both. The served store is
not touched. Copy the bundle to another disk afterwards: the backup root is on the volume
of the store.

To go back to a bundle, stop arbora and the engine first. Then restore into an empty
folder and put it in the place of the store. `--shards` is the `shard_count` in the
`MANIFEST.json` of the bundle:

```bash
mkdir "$STORE.restored"
medulla-server restore --bundle "$MEDULLA_BACKUP_ROOT/<bundle>" \
  --persist-dir "$STORE.restored" --shards <shard_count>
mv "$STORE" "$STORE.before"
mv "$STORE.restored" "$STORE"
```

Start the engine and arbora. The first start reads the whole store and takes longer.

The accounts that people connected at other services are not in the bundle. With
`SECRETS_VAULT_URL` they are in the backup of that store. Without sign-in and without such a
store, copy the files `connected-accounts` and `connected-accounts.key` from the folder
`access` of arbora's data directory, and keep them as safe as a password. Without them,
people connect their accounts again.
Remove `$STORE.before` only after you have read your data. Both folders must be on the same
disk, because the engine refuses a store file that was copied. For the same reason a copy
of the store folder is no backup.

A bundle holds the graph, the key-value entries, the SQL tables, the agent library and the
rights. It does not hold stored files, time series, state machines and analytics jobs, and
the engine has no command that backs them up. The report names every store that is left
out in `stores_not_in_bundle`.

These commands need the secret of the engine. An installation without sign-in has none, so
it can not make a backup in this version.

The commands print digests, counts and the names of bundles, and no address, person,
credential or content. The backup and the way back are proven on a real engine: a person
reads the same records from arbora before the loss and after the restore.

## Release model

The release workflow builds the wheel after the quality and scanner jobs pass.
PyPI publication runs only for an explicit version tag and uses the protected
`pypi-publish` environment. A push to `main` updates source and documentation;
it does not publish a package.

See [Capability status](status.md) before deployment. Capability-gated paths
remain unavailable whenever their required authority is absent or unverified.
