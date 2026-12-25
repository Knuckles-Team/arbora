# MCP server composition

`arbora.mcp_server` owns the arbora transport and composition boundary. The
action implementations remain in the agent plane and medulla; arbora
registers them once and exposes the same core through MCP and REST.

<ol class="site-flow" aria-label="MCP serving composition">
  <li class="site-flow__step"><span class="site-flow__title">Start</span><span class="site-flow__body">The <code>arbora</code> command starts the single serving lifecycle.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Compose</span><span class="site-flow__body">The server binds the shared tool and REST application runtime.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Connect authority</span><span class="site-flow__body">Typed meristem services and medulla clients supply domain behavior.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Open the fleet</span><span class="site-flow__body">Lazy fleet meta-tools expose admitted connector services.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Host co-services</span><span class="site-flow__body">Overstory and messaging use the same composed process authority.</span></li>
</ol>

The serving lifecycle mints process authority, bootstraps the engine, installs
the gateway application adapter, attaches the lazy fleet surface, starts the
native WebUI host when configured, and then serves `stdio` or
`streamable-http`. Optional WebUI imports remain lazy.

The fleet loader uses Arbora's native multiplexer. Its Medulla-backed catalog read
is capability-gated on the generated kind-only `AgentComponent.Search` client
contract. When that authority is unavailable, catalog refresh fails closed; it
does not substitute a static reader. See [Capability status](status.md).

## Resident tool surface

The server registers exactly ten resident tools: the six MCP verbs
`find`, `ask`, `why`, `write`, `act`, `manage`, plus the four fleet
meta-tools `find_tools`, `load_tools`, `unload_tools`, `multiplexer_status`.
No other MCP tool is registered; every other capability is reached through
`act`/`manage` or the generated `/api/v1` HTTP surface mounted alongside the
explicit protocol-route table (`arbora.api.http.protocol_routes`).

The four fleet meta-tools map to internal fleet operations as follows — this
is the published parity inventory for the resident-fleet slice of the
tool-to-operation parity requirement:

| Fleet meta-tool | Destination operation |
|---|---|
| `find_tools` | `fleet.catalog.search` |
| `load_tools` | `fleet.tools.load` |
| `unload_tools` | `fleet.tools.unload` |
| `multiplexer_status` | `fleet.status` |

The surface is the same whether `GRAPH_SERVICE_ENDPOINTS` names an engine or not.
Without the setting arbora starts the engine itself and uses its address. If that
fails, the start ends with a message that names both ways out.

An operation that could only refuse in this version is not listed. An agent run gets
the same six verbs, never a name from inside arbora.

## What an agent run may do without a question

While the engine has no experience with a kind of write, it asks for a confirmation. An
agent run can not give it: its plan puts one question to its person. The person answers in
the approval inbox, or sends the same call with its `plan_ref` themselves, in
the web client or another program of `AUTH_PERSON_CLIENTS`. The refusal names the `approval_id` and says in `next` what the run has to do. One
run asks about at most 20 different calls, and a refused call is not asked again.

`find` shows in `free_in_run` which writes need no question in a run:

- `always`: reports of the run, for example `skills.friction.report`, and `research.web`.
- `run_scope`: `memory.write` with `scope: run`. Only this run finds these notes, and they
  end after 7 days or at `expires_in_s`. A write into the person's memory asks.
- `reads_only`: `execution.run` without a confirmed list of writes.

## Notes with an end, messages and charts

- `memory.write` takes `expires_in_s`. After that time `memory.read` answers
  `found: false` and `memory.list` leaves the entry out. **The text itself stays in the
  store until the next write with an end time in the same namespace.** That write empties
  the ended entries among the first 4,000 of the namespace. To remove a confidential text
  at once, call `memory.delete`.
- `messaging.channels.list` names the channels that the operator configured. Set
  `MESSAGING_CHANNELS` to a comma-separated list of `platform:channel`, for example
  `telegram:4242,telegram:777`; the default channel always belongs to it.
  `messaging.send` sends a text to one of them. A person approves each message first.
- `charts.describe` says in words what a render result reports: the number of rows, the
  level of detail, and whether the chart is exact or an approximation.

## Settings on the command line

`setup-config reference` prints every option, `setup-config generate` writes a
configuration for a profile, and `setup-config doctor` checks it. Settings of the whole
process are changed in the configuration file, followed by a restart. No operation
returns the value of a secret.
