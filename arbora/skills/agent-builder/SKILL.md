---
name: agent-builder
skill_type: skill
description: >-
  Create an agent through Arbora's door: save an assistant profile, run it,
  check the result, and publish a governed library agent once it works. Load
  when the person asks to create, configure or publish an agent. Not for using
  existing agents or connector tools (use using-arbora) and not for building a
  connector or a skill (use their builder skills).
license: MIT
tags: [arbora, agents, builder]
metadata:
  version: '1.0.0'
---

# Building an agent

Two steps: a profile that holds the instructions, then a library agent that is
governed, published and run by its name. Every call goes through the door; see
`using-arbora` for the call
shape, preview and resubmit.

## Steps

1. Look first: `ask(op="builtin.agents.list", params={})` lists the agents and
   templates Arbora ships. Start from one that is close; do not write a
   duplicate. Verify that none already does the job.
2. Save the profile: `write(op="assistant.profile.put", params={"profile_id":
   "release-notes", "name": "Release notes", "instructions": "Summarise the
   merged changes since the last tag, one line each.", "tool_allowlist": []},
   idempotency_key="profile-1")`.
   Keep `tool_allowlist` to the tools the agent needs; an empty list grants
   none. Verify with `ask(op="assistant.profile.get", params={"profile_id":
   "release-notes"})`.
3. Do not run the profile: `agents.run` with `assistant_profile_ref`, a role
   (`role_instance_id`) or a limit in the message metadata (`tool_allowlist`,
   `scope_ceiling`, `delegated_grants`) is refused with `RUN_LIMIT_NOT_ENFORCED`,
   because this version holds no run to them. Do not drop the field to get past
   the refusal; the run would then have no limit.
4. Publish the agent: `act(op="agents.library.create",
   params={"item": {...}}, idempotency_key="publish-1")`. The item is a digest-bound record (role, model
   profile, skills, tools, policy digest); call `find(op="agents.library.create")`
   and fill the schema it returns, never invent digests. The engine refuses an
   item it cannot verify; fix the named field and resubmit.
5. Confirm it is served: `ask(op="agents.library.get", params={"id": "<agent id>"})`
   and run it by its name: `act(op="agents.run", params={"message": {"role":
   "user", "messageId": "m1", "parts": [{"kind": "text", "text": "Summarise
   v1.2"}], "metadata": {"agent_name": "release-notes"}}},
   idempotency_key="run-release-notes-1")`. Read `result.value.status.state`;
   `completed` is success, anything else is reported as it is.

## Mistakes

- Putting secrets or private paths in `instructions`; they are stored and shared.
- Granting every tool "to be safe"; the allowlist is the agent's authority.
- Reusing an `idempotency_key`; the second run replays the first.
- Calling an agent finished after one green run; run three different inputs.
