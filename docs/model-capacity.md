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
caller owns. A paused agent finishes the model request in flight and waits before the
next one; only requests to registered endpoints are held. The pause lives in the process
that runs the agent, so a restart resumes the reclaimed run.
