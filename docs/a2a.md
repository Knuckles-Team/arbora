# A2A

A program that speaks the agent-to-agent protocol works with arbora at one address:
`POST /a2a`. A run that starts there is the same run as one from the web page or from an
MCP client. It has the same agents, limits, approvals and record.

## Find out what is served

Read the card at `/.well-known/agent-card.json`. It needs no sign-in. It names the address,
the way to sign in, the media and what is switched on: streams, notifications and the
history of a task. It names no agent, because an unknown reader learns nothing about what
is installed.

After signing in, `agent/getAuthenticatedExtendedCard` answers the same card with the agents
that you may start. A message starts one of them with `"metadata": {"agent_template": "<id>"}`.
Without a name, arbora looks for a stored workflow that answers the question. When there is
none, a question for several agents is split: each part goes to the agent that fits it, and the
assistant takes a part that no agent fits. The task says in `metadata.arbora.choice` who was
chosen and why.

`arbora.op/invoke` with `agents.run` starts a use case by its name, with
`"workflow": {"id": "usecase/<id>"}` beside the message.

To see the plan first, invoke `agents.plan` with the `question`. It starts nothing and answers
the steps, their agents and a reference in `plan`. `agents.run` with the same words and this
`plan` runs exactly what was shown. Arbora refuses the start when an agent of the plan changed,
or when the plan is older than ten minutes. Ask for a new plan then. Without `plan`, arbora
plans anew and can split a question in another way.

## Sign in

Send `Authorization: Bearer <token>` with each request. The token comes from the identity
provider of this arbora. To start an agent, it has to be the token of a person: a service
sign-in can not start agents in this version.

An arbora without sign-in takes its local secret as the token. Only programs that can read
the secret on that machine reach it. A request without a token is refused on every arbora.

## Methods

Each method is one operation of arbora. The rights, limits, approvals and audit of that
operation hold, and it is served over HTTP and MCP too.

| A2A method | Operation |
|---|---|
| `message/send`, `message/stream` | `agents.run` |
| `tasks/get`, `tasks/resubscribe` | `agents.tasks.get` |
| `tasks/list` | `agents.tasks.list` |
| `tasks/cancel` | `agents.tasks.cancel` |
| `tasks/pushNotificationConfig/set`, `get`, `list`, `delete` | `agents.tasks.push.set`, `get`, `list`, `stop` |
| `agent/getAuthenticatedExtendedCard` | `a2a.card.get` |
| `arbora.op/invoke` | the operation that `op` names |

Another method is refused with code `-32601`. A refusal carries the same code and the same
reason as over HTTP, in `error.data.error`.

`message/send` waits for the reply. With `"configuration": {"blocking": false}` it answers at
once with the task. `message/stream` sends the events of the task as they happen.

Only a person decides on a question of a run, on the page of arbora. Nothing that a program
sends over A2A confirms a plan or answers for the person.

A new arbora asks for a confirmation before a program starts an agent, and refuses the call
with `CONFIRMATION_REQUIRED`. Whoever is signed in on the page of arbora with the right to run
agents can start the agent there. The operator can let a program start agents itself:

- For a program in which a person writes the messages, for example a terminal, name its client
  in the setting `AUTH_PERSON_CLIENTS`.
- For another program that a person has signed in to, write a row for `agents.run` and this
  person in `standing_authorizations.json`, in the folder of the configuration of arbora.

Arbora does not check the text of a reply before you read it. Only the caller that started a
run can read its reply.

Some fields of a message belong to arbora, for example the name of the person or the session.
A message that sets one is refused with `INVALID_ARGUMENT`. A message whose metadata limits
its run, with `role_instance_id`, `assistant_profile_ref`, `tool_allowlist`, `scope_ceiling`
or `delegated_grants`, is refused with `RUN_LIMIT_NOT_ENFORCED`. An empty value counts too.

## Send once

A message starts one run, also when you send it again: the `Idempotency-Key` header names the
send, and without it the `messageId` does. Reusing a key with the same normalized
request returns the same task. Reusing it with a different request is a conflict.
Task reads, listing cursors, and cancellation are isolated to the verified
tenant and task owner.

## How long a run lasts

The access token of the request starts a run. The run does not end with that token, nor with a
sign-out on a device. It works for its person until it is done, and at most for the time that
the operator allows (`ARBORA_RUN_MAX_LIFETIME_SECONDS`, four hours by default). Then it ends with
the reason `DELEGATION_ENDED`. Before each step arbora checks the person and their rights again.
The reasons `PERSON_DISABLED`, `RIGHT_LOST`, `DELEGATION_REVOKED` and `SESSIONS_ENDED` say what
changed. The end of a run is always recorded.

## Reply persistence and bounds

Reply artifacts contain at most 65,536 characters. Larger replies are unavailable
as artifacts, not silently shortened and presented as complete. A task's native
WorkItem status remains authoritative independently of artifact availability.

`tasks/get` reads complete terminal RunEvent JSON from the caller-authorized
graph after verifying task ownership. The event payload is bounded at 1 MiB,
including Unicode escaping and metadata. Events exceeding that bound or failing
serialization retain their original identity and completion type in an explicit
payload-error record. This record never contains partial JSON or fabricated output. Task reads preserve
the native status and return no artifacts plus `metadata.arbora.reply` with
`status: unavailable` and reason `payload_too_large`, `payload_serialization_failed`,
or `reply_too_large`. Missing events yield no artifact; malformed or conflicting
stored payloads refuse. A local cache is not evidence of durable recovery.

## Inline text files

Messages accept `file` parts with a `file` object containing base64 `bytes`,
`mimeType: "text/plain"`, and an optional `name`. File content must be nonempty
UTF-8 text. A message may contain at most eight files and 65,536 total decoded
file bytes, further bounded by `MAX_UPLOAD_SIZE`. The decoded text follows the
same routing, redaction, authorization and model-input path as text parts.
Names are labels only. URI references, invalid encodings and other media types
are refused before task creation. Image input remains unavailable pending the
selected model's authoritative media capability contract.
