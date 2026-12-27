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

## What your agents remember of you

A run starts with the memories that are nearest to your request by their meaning. The run
shows them as a step, and the model gets them as data with author and time, not as an
instruction. Every door does the same: the page, a chat, the terminal and MCP.

- `memories.keep` keeps a text that you state. At the end of a completed run arbora keeps its
  short result by itself. Before the first memory you read once what is kept.
- `memories.list` shows all of it. The author is you, or the agent and run that wrote it. The
  engine reads the author from the signed run, so no agent can write as you. Without sign-in
  the author is marked as not verified.
- `memories.correct` replaces a text, and `memories.delete` removes one. **Deleted: no search
  or run finds it any more. A copy stays in the store's journal file.** Earlier chats and
  records of runs that quote the text keep their words.
- `memories.switch` with `enabled: false` switches it off. Nothing is recalled or kept then,
  and what is there stays until you delete it.
- An agent that calls `memories.keep` asks first, as with every write. Where people sign in, an
  approver answers that question. On your own page your call is the confirmation.

Not kept is the result of a run that read a file, a secret, stored data or a connector. The
same holds for a run that another run started, for a later part of a conversation and for a
run that was taken up again. A text that looks like a secret, or speaks of money, health or
a place, is refused. This check knows words and can miss one. Other people never get your
memories; an administrator of the store can read them.

The engine has to serve an embedding model. Without one a run goes on and says so. An operator
sets the bounds with `ARBORA_MEMORY`, a JSON object. All fields are optional.

| Field | Meaning |
|-------|---------|
| `enabled` | `false` switches the memory off for the whole installation. Default `true`. |
| `entries` | How many memories a run gets at most. Default 5. |
| `tokens` | The size of these memories together, in tokens. Default 800. |
| `connectors` | Names of connectors whose answers may be part of a kept result. Default none. |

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
