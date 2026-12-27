# Model endpoint capacity

Arbora runs every model request inside a slot of its model. The number
of slots is the engine's answer for that endpoint (the `model_capacity` decision), asked
at each acquire. Arbora holds no limit of its own except one: an endpoint with **no
declared capacity** runs one request at a time until its entry says otherwise.

## Settings

A model endpoint is an entry of the model registry, given either as the `CHAT_MODELS`
list or as the file named by `MODEL_REGISTRY_PATH`. Add a `capacity` section to the entry:

| Field | Meaning |
|-------|---------|
| `group` | Name of the accelerator group the endpoint draws slots from. |
| `initial` | Concurrency the engine starts the endpoint at. |
| `min` | The lowest limit the engine may narrow it to. |
| `ceiling` | The highest limit the engine may raise it to. |
| `cell_ceiling` | The hard cap of the endpoint's capacity cell; `ceiling` may not exceed it. |
| `group_slots` | Slots of the group available to all endpoints that name it. |
| `wait_seconds` | Optional. How long a request waits for a place. Default 3600. |
| `slow_after_seconds` | Optional. From when on an answer counts as slow. Not set means that no answer is slow. |

The first six fields are required. An entry that omits any of them is treated as declaring
nothing: the endpoint falls back to a limit of 1, and arbora logs one warning for it at
start.

Each slow answer halves the limit, down to `min`. Each other answer gives one place back,
up to `ceiling`. Set `slow_after_seconds` only to a time that your model never needs when it
works well: a model that thinks can need a minute. Several failures in a row close the
endpoint for a short time. A run that a person stops counts as neither.

Example (`CHAT_MODELS`):

```json
[{"id": "local", "base_url": "http://model-host:8000/v1", "model": "local-model",
  "capacity": {"group": "gpu", "initial": 16, "min": 1, "ceiling": 16,
               "cell_ceiling": 16, "group_slots": 16}}]
```

## Who may choose a model

A run uses the first model of the list, or the one that `default` names in the file. A person
can choose another one for a message: a program sends its id as `arboraModelProfile` in the
metadata of the message. `models.list` shows what this person can choose.

| Field | Meaning |
|-------|---------|
| `name` | Optional. The name that a person reads. |
| `provider` | Optional. Shown beside the name. |
| `readers` | Optional. Who may choose the model: `idm:<role>`, `group:<id>`, `usr:<id>`, or only `everybody`. Without it everybody who may start a run can choose it. |

The default model works for everybody, whatever its `readers` say. A name that is not for this
person is refused with the names that are. The agents below a run always use the default. Nobody
reads the address or the key of a model there.

## Who gets the next place

The limit counts for everything together: the runs, their sub-agents, the planner and the
chat. A request above the limit waits in arbora.

- A free place goes to the run with the fewest requests under way, and then to the one that
  waits the longest. A run and its sub-agents count as one run.
- Models that name the same `group` share its `group_slots`.
- The time limit of a run stands still while the run waits. A tool or a model that takes
  long is work, and the time limit counts it.
- After `wait_seconds` the run ends with the reason `NO_PLACE_AT_MODEL`.
- A run that is stopped while it waits leaves the line at once.

## Several arbora processes

Set `ARBORA_REPLICAS` to the number of processes. Each process uses its equal part of the
places, and at least one. A model with fewer places than processes refuses the start. The
health report shows `model_processes` as `degraded` when another number of processes is
alive than the declared one.

A dependency plan runs at most `max_concurrency` steps at once (`ARBORA_TASK_PLAN`). It may
be as large as the number of places of the default model. The engine has bounds of its own
for one plan and names them when a plan is larger.

## The bounds of a run

`ARBORA_RUN_BOUNDS` is a JSON object with the bounds of each run. All fields are optional.

| Field | Meaning |
|-------|---------|
| `requests` | Model requests of the run. Default 50. |
| `tokens` | Input and output tokens together. Not set means no bound. |
| `tool_calls` | Tool calls of the run. Not set means no bound. |
| `seconds` | Seconds in which the run works. Waiting does not count. Default 600. |
| `open_seconds` | Seconds from the start to the end, with all waiting. Not set means no bound. |
| `steps` | Steps of a dependency plan. Not set means no bound. |
| `ready_tries` | How often a run sends a call again while arbora still reads the connector. Default 20. |
| `ready_seconds` | How long the run waits for one such call. Default 60. A fleet that takes longer to load needs more. |
| `repeated_call_hint` | After how many equal calls with the equal answer the model is told so. Default 3; 0 is never. |
| `repeated_call_end` | After how many equal calls with the equal answer the step ends as failed. Default 10; 0 is never. An agent that asks again until a long job is done needs more. |
| `program` | What one program of the run may use, as an object. See below. |

The model writes programs, and a program calls the tools. `program` has these fields:

| Field | Meaning |
|-------|---------|
| `seconds` | Seconds in which one program works. Waiting for a tool or a person does not count. Default 30. |
| `memory_mb` | Memory of one program in MiB. Default 128. |
| `calls` | Tool calls of one program. Default 1000. |
| `changes` | Changes of one program before a person is asked for more. Default 20. |
| `run_reads`, `run_changes` | Reads and changes of all programs of the run together. Default 1000 each. |
| `printed_chars` | Characters that the model reads of what a program printed. Default 4000. |
| `faults` | Programs with a fault, one after the other, before the run ends. Default 10. |
| `wait_seconds` | Seconds that a program waits in its place for the word of a person. After that the run is put aside, and it goes on after the decision. Default 900. |
| `waiting` | How many programs of one arbora process may wait so at the same time. One more is put aside at once. Default 32. |
| `questions` | Questions of the run to its person that are open or were answered with a no. One more ends the run. Default 20. |
| `layers` | Layers of the process of a program that must be there. Without one of them no program runs. Default none. |

`null` takes a default away. The log of the start names each bound that a run does not have. A run that meets a bound ends without a result. It names the
bound and the field that an operator can raise. The finished steps of a plan can be read
with `runs.steps`.

A run that waits for a connector does not work, so `seconds` stands still. When the tries or
the seconds are used up, the run ends with the reason `CONNECTOR_NOT_READY`. A connector
that was refused or does not answer is not waited for: the model gets that answer at once.

## Seeing the limit

`capacity.agents.running` returns `model_limits`, one row per configured endpoint:
`limit` (requests in flight allowed), `source` (`engine` when the engine answered,
`fallback` when no capacity is declared or the engine gave no decision, `unasked` before
the first request) and a `reason` for a fallback. `in_use` and `waiting` count the requests
of the arbora process that answers. An agent that waits shows `waits_for_model`: the
endpoint, its position in the line and how long it waits. The metrics
`arbora_model_requests` and `arbora_model_wait_seconds` show the same over time.

## A budget for a tree of agents

An agent may start agents, and those may start more. Arbora sets no limit on their number.
A budget bounds what they use together: tokens, cost, and working time in seconds.

- Name it with the start: `agents.run` with `budget: {"tokens": 200000}`. The parts are
  `tokens`, `cost` and `seconds`; name one or more of them.
- Or give one to every start that names none, with the setting
  `ARBORA_TREE_BUDGET={"tokens": 200000, "cost": 5}`.
- A person may name more than that. `ARBORA_TREE_BUDGET_MAX={"tokens": 2000000}` is the most
  that a start or a raise can give, and it also bounds each part that a start does not name.
- Without any of these there is no limit. The plan and the task record then say "no limit set".

The first run has the budget, and every request of every agent below it counts there, in all
processes and after a restart. Before each model request arbora reserves what the request may
use, and settles afterwards. A request that does not fit waits for those that work. When
none works any more, the budget is used up: no further request starts and the run ends with
`BUDGET_USED_UP`. Steps that are done stay done. The record says in `budget.left` what nobody
used, because a request that needs more than the rest ends the budget too.

`agents.tasks.raise_budget` gives a run a higher budget, and goes on when the budget had ended
it. The answer names the run that works now: a new one, which takes over the finished steps and
what was used. Only a person can raise a budget. An agent can neither raise nor name one.
A run with files, or one whose unfinished agent had sent an approved call, does not go on;
start it anew.

- **Cost** needs the price of each model: `"price": {"input_per_million": 0.5,
  "output_per_million": 1.5}` in its entry of `CHAT_MODELS`, in the currency of the budget. With
  a cost limit, a start is refused while the model of the agents has no price. Write a
  price of 0 for a model that costs nothing. Without a cost limit the record counts such
  requests as `requests_without_price`.
- **Working time** adds up the seconds of all model requests and tools of all agents. The time
  in which a run waits for a person, for a place or for another agent does not count.
- A run that was cut off in a model request counts that request as used in full.
- When the account can not be read, no request starts, and the run ends with
  `BUDGET_NOT_KNOWN`.
- The question that splits a request into parts comes before the run. What it used counts as
  soon as the run has its account, even when that goes over the budget.
- `rlm.run` spends from the tree of the agent that starts it. Started by a person it has a
  budget of its own, which its answer shows.

## Pausing and resuming an agent

`agents.tasks.pause` and `agents.tasks.resume` hold and release a running agent the
caller owns. The pause is written into the run's durable WorkItem record, so every
replica sees it, and `agents.tasks.cancel` reaches a run in any replica too. A paused run
is still paused after a restart of arbora, and a resume goes on with the steps that are left.

An administrator (`ops:admin`) can stop, pause and resume the run of another person. They
see only its state, and the run never works with their rights. So a paused run that no
arbora process holds any more is resumed only by its own person. The administrator needs the
id of the run. The person reads it in `capacity.agents.running` or `agents.tasks.list`, and
the audit event of the start (`agents.run`) holds it as `run_id`.

- A paused agent finishes the model request in flight, then waits before asking for its
  next model slot. It holds no slot while paused, so other runs use it.
- While paused the agent renews its lease, so its claim is not lost. If the renewal is
  refused (the lease was lost) the run stops with an error rather than carrying on.
- A pause of a run holds every run below it as well. A pause of one child holds only its
  own branch, and it stays when the tree goes on.
- The time limit of the run stands still while it is paused. A pause has no end of its own.
  After `ARBORA_RUN_PAUSE_NOTICE_S` seconds (default one day) arbora reminds the person
  once. With `ARBORA_RUN_PAUSE_MAX_S` a paused run ends after so many seconds, with the
  reason `PAUSED_TOO_LONG`.
- A resumed run goes on only with the rights that its person has now.
- A pause means something only while the run is leased or running. A run that ends is no longer listed or held; if it goes back to pending for a retry it keeps the pause and is paused again once it is held, and it can be resumed then.
- Every model request reads the record once. A failed read is retried 3 times; a run nobody paused then goes on, but a run last read as paused keeps holding while the read fails.
- A call that waits for a run is answered after `ARBORA_RUN_ANSWER_S` seconds (default 25)
  at the latest, with the id of the run and its state. The run goes on. Keep the value
  below the limit that your clients have for an answer. With `blocking: false` the answer
  comes at once.
- A run that is not the caller's, or that is no longer running, answers `NOT_FOUND`
  without saying which; pausing a paused run, or resuming a running one, answers `CONFLICT`.

## Stopping agents

`agents.tasks.cancel` stops one run and everything below it. When another process works on
the run, that process sees the stop before the next step, model request or tool call. A call
that already runs ends at the latest with the next renewal of the lease, after about 40
seconds.

`agents.autonomy.stop` stops all your running agents at once and lets no new one start. It
asks no second question. `agents.autonomy.lift` lets agents start again; what was stopped
stays stopped. `agents.autonomy.state` shows both stops.

- With `scope: all` an administrator (`ops:admin`) stops the agents of everybody in the
  tenant. Only an administrator can take that back.
- Only a person can stop or lift. An agent, a schedule or a program can not.
- The stop is a record in the engine. It holds in every process and after a restart.
- The process that gets the call ends its runs at once. Another process looks every two
  seconds while an agent works there, also in a long model request.
- While the record can not be read, no agent starts and a run does not go on.
