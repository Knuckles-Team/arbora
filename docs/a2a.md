# Unary A2A facade

Arbora exposes one authenticated, unary-only A2A boundary over the existing
meristem WorkItem and signed agent-dispatch authorities. It does not
create an A2A-specific task database, broker, worker, or orchestration loop.

## Discovery and transports

The authenticated Agent Card is served at
`/.well-known/agent-card.json`. The card advertises JSON-RPC at `/a2a`,
`text/plain` messages, bearer
security. It lists streaming, push notifications, and state transition history
only while the host serves them.

A person or an agent that works through the MCP tools uses operations for the same
tasks. They are arbora operations with their own parameters:

| A2A JSON-RPC | Operation | Required scope |
|---|---|---|
| `message/send` | `agents.run` | `kg:write` |
| `tasks/get` | `agents.tasks.get` | `kg:read` |
| `tasks/list` | `agents.tasks.list` | `kg:read` |
| `tasks/cancel` | `agents.tasks.cancel` | `kg:write` |

A `message/send` on `/a2a` that waits for its reply is refused with
`OUTPUT_REVIEW_UNAVAILABLE` while the host has no reviewer for agent replies. No
agent runs. Use `message/stream` instead; the Agent Card says so too.

This version does not review agent replies. A reply over `message/stream`, and a task
that is read after `blocking: false`, is returned without a review. Over A2A, only
the caller that started a run can read its reply.

A message whose metadata limits its run, with `role_instance_id`,
`assistant_profile_ref`, `tool_allowlist`, `scope_ceiling` or `delegated_grants`, is
refused with code `-32004` and reason `RUN_LIMIT_NOT_ENFORCED`; `data.field` names the
field. An empty value counts too. This version holds no run to these limits.

`message/send` requires an `Idempotency-Key` header on the native A2A route. Reusing a key with the same normalized
request returns the same task. Reusing it with a different request is a conflict.
Task reads, listing cursors, and cancellation are isolated to the verified
tenant and task owner.

<ol class="site-flow" aria-label="A2A request flow">
  <li class="site-flow__step"><span class="site-flow__title">Authenticate</span><span class="site-flow__body">The A2A route establishes a verified bearer GraphSession.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Normalize</span><span class="site-flow__body">The typed unary service resolves one canonical capability request.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Admit</span><span class="site-flow__body">The WorkItem authority applies tenant, ownership, and idempotency fences.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Dispatch</span><span class="site-flow__body">meristem receives a signed agent request.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Record</span><span class="site-flow__body">RunTrace and tool-call provenance bind the result to the request.</span></li>
</ol>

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

## Tool-subset assembly status

The intended multiplexer exposure is the smallest authorized tool subset that
covers the selected agent graph within the caller's context budget. This is not
treated as an advisory list: execution must cryptographically carry and enforce
the exact selection.

The current medulla `AgentAssemble` operation returns unavailable, and
the signed AU `AgentTurnEnvelope` has no allowed-tool-subset field.
Therefore a request containing `contextBudgetTokens`, or any route decision with
a non-empty selected-tool set, fails closed before durable admission. Ordinary
routing to an existing authorized agent remains live.
