---
name: using-arbora
skill_type: skill
description: >-
  How to use Arbora's one MCP door from a coding agent: find a capability, read,
  change with preview and approval, call a connector tool, run an agent, hand a
  session over. Load before concluding that a tool or skill is missing and
  before changing anything through Arbora. Not for building a connector, skill
  or agent (use the builder skills) and not for working on Arbora's own code
  (use arbora-development).
license: MIT
tags: [arbora, door, mcp, intent-tools]
metadata:
  version: '2.0.0'
---

# Using Arbora

Arbora is one door with six tools: `find`, `ask`, `why`, `write`, `act`,
`manage`. Every operation, connector tool, skill and agent is reached through
them. Each takes `op="<operation id>"` with `params={...}`, or `intent="plain
words"` with `op` empty. Every answer is `{"ok": ..., "result" or "error": ...,
"meta": ...}`; read `ok` and `error.code` before you go on.

## Steps

1. Find: `find(intent="list nodes by label")`. Each match in `result.items` has
   `op`, `verb`, `summary`, `params_schema`, `scopes`, `confirm` and a copyable
   `example`. Nothing found does not mean nothing exists: reword and call again.
2. One operation: `find(op="eg.graph.GetNodesByLabel")` returns its full spec.
3. Read with the tool named in `verb`: `ask(op="eg.graph.GetNodesByLabel",
   params={"label": "Agent", "limit": 10})`. A direct call needs the exact verb
   (`why` for `access.check`: `why(op="access.check", params={"graph": "main",
   "agent_id": "agent-1"})`); an `intent` may resolve across read verbs.
4. Change: call `write`, `act` or `manage` with the op and an
   `idempotency_key` (any unique string; a call without one is refused
   `INVALID_ARGUMENT`, and a retry with the same key replays, not repeats). When the spec
   shows `confirm` set to `plan`, the first answer is a preview: `result` is null and
   `meta.plan` holds `plan_ref`, `expires_at_ms` and `resubmit`. Show the
   preview to the person, then send `resubmit.arguments` exactly (the same op
   and params, `plan_ref`, `execute=true`) with the same `idempotency_key`. Operations with `confirm` set to `none`,
   such as the workstream ones, run on the first call.
5. A connector tool: `act(op="fleet.call", params={"server": "bank", "tool":
   "list_accounts", "arguments": {}}, idempotency_key="call-1")`. `find` names the server and tool.
6. An agent: `act(op="agents.run", params={"message": {...}}, idempotency_key="run-1")`; report the run
   result as returned. To create an agent, use `agent-builder`.
7. A skill that is not installed: `find(intent="<topic>")` lists skills beside
   operations; read `skill://<name>/SKILL.md` and follow it.

## Hand a session over

`write(op="workstream.checkpoint", params={"harness_session_id": "s1",
"workspace_root": "/path/to/project", "summary": "what was done and what is
left", "run_ids": [], "trigger": "manual"}, idempotency_key="handoff-1")`. The next session: `ask(op="workstream.get",
params={"workspace_root": "/path/to/project"})`. The plugin attaches and
checkpoints on its own; do this by hand only to pause on purpose.

## When it fails

| Answer | Do |
|---|---|
| `AUTH_REQUIRED` in a hook | Run `arbora plugin login --harness <harness>` once, finish the browser sign-in. |
| `SCOPE_REQUIRED`, `SUBJECT_ACCESS_DENIED` | The person lacks the grant; say so, do not retry another way. |
| A preview came back, nothing ran | Resubmit the identical call with `plan_ref` and `execute=true` before it expires. |
| `INTERNAL` with `unmapped_code` `ANONYMOUS_EFFECT_NOT_ADMITTED` | The door runs without sign-in and admits no effect that runs a model; sign in, then retry. |
| `UNAVAILABLE` | A dependency is down; report it, do not invent a result. |

Install: `arbora plugin install --harness claude-code` (also `opencode`,
`codex`, `grok`).
