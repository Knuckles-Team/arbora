# Model endpoint capacity

Arbora runs every model request of a registered model endpoint inside a slot. The number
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

All six fields are required. An entry that omits any of them is treated as declaring
nothing: the endpoint falls back to a limit of 1, and arbora logs one warning for it at
start.

Example (`CHAT_MODELS`):

```json
[{"id": "local", "base_url": "http://model-host:8000/v1", "model": "local-model",
  "capacity": {"group": "gpu", "initial": 16, "min": 1, "ceiling": 16,
               "cell_ceiling": 16, "group_slots": 16}}]
```

## Seeing the limit

`capacity.agents.running` returns `model_limits`, one row per configured endpoint:
`limit` (requests in flight allowed), `source` (`engine` when the engine answered,
`fallback` when no capacity is declared or the engine gave no decision, `unasked` before
the first request) and a `reason` for a fallback.

## Pausing and resuming an agent

`agents.tasks.pause` and `agents.tasks.resume` hold and release a running agent the
caller owns. The pause is written into the run's durable WorkItem record, so every
replica sees it and a restart does not lose it: a run reclaimed after a restart or after
its lease expired reads the record and stays paused.

- A paused agent finishes the model request in flight, then waits before asking for its
  next model slot. It holds no slot while paused, so other runs use it.
- While paused the agent renews its lease, so its claim is not lost. If the renewal is
  refused (the lease was lost) the run stops with an error rather than carrying on.
- A run has no deadline of its own beyond the lease; a delegation that expires while the
  run is paused refuses the resume of a reclaimed run.
- A pause means something only while the run is leased or running. A run that ends is no longer listed or held; if it goes back to pending for a retry it keeps the pause and is paused again once it is held, and it can be resumed then.
- Every model request reads the record once. A failed read is retried 3 times; a run nobody paused then goes on, but a run last read as paused keeps holding while the read fails.
- Only requests to registered model endpoints are held.
- A run that is not the caller's, or that is no longer running, answers `NOT_FOUND`
  without saying which; pausing a paused run, or resuming a running one, answers `CONFLICT`.
