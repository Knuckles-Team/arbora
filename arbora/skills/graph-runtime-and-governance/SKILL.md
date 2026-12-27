---
name: graph-runtime-and-governance
skill_type: skill
description: >-
  Configure, observe, audit, secure, and troubleshoot an already-installed
  Arbora runtime. Use for health checks, incidents, compliance, sessions,
  traces, cache or secret operations, tool discovery and loading, intent routing,
  policy verification, coverage checks, or recovery within the deployed
  topology. For provisioning, profile changes, topology changes, connector
  rollout, or upgrades, use arbora-deployment.
---

# Graph runtime and governance

Diagnose from observed state, keep the governance limits, and prove recovery on
the path people use.

Installation, topology, connector rollout and upgrades belong to
`arbora-deployment`.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. The tables name operations by
id. Read the parameters of one with `find(op="<operation id>")` before the first
call, and use the tool its `verb` names. An operation this list does not name may
exist: search with `find(intent="...")`.

## Choose the operation

| Need | Operation |
|---|---|
| Is it healthy | `ops.doctor`, `fleet.status` |
| Settings of this arbora and what differs from the default | `ops.config`, `config.layers.get`, `ops.config.set` |
| The model route and the business profile that role runs follow | `roles.settings.get`, `roles.settings.set` |
| Runs and their failures | `runs.metrics`, `runs.events`, `runs.execution_graph` |
| Harness sessions and their cost | `sessions.browse`, `sessions.search`, `sessions.costs`, `usage.read` |
| Audit trail and whether it is intact | `identity.audit.list`, `identity.audit.verify`, `identity.audit.export` |
| May this caller do this | `access.check`, `access.explain_policy` |
| Temporary rights | `access.elevation.request`, `access.elevation.list`, `access.elevation.revoke` |
| Policies | `policy.read`, `policy.bundle.validate`, `policy.bundle.bind` |
| Approvals and their rules | `approvals.list`, `approvals.decide`, `approvals.rules.list`, `approvals.rules.set`, `approvals.rules.remove` |
| Connected servers and tools | `fleet.servers`, `fleet.tools`, `fleet.catalog.search`, `fleet.servers.register` |
| Seed missing secrets of a service | `secrets.sync` |
| Maintenance | `ops.maintenance.status`, `ops.maintenance.run` |

`ops.config.set` needs a confirmation by a signed-in
person on the console page, with a fresh second factor. When people sign in only through
an identity provider that sends no second factor, nobody can confirm them: change the
setting or make the backup on the host, and look for no way around it. A setting belongs to the whole process; the answer says
whether a restart is needed. A backup copies the whole engine store, and a restore
prepares a copy that the operator then puts in place. No operation returns the value
of a secret.

## Workflow

### 1. Set the scope

Name tenant, service, session and time. Separate reading from repairing. Note the
current state before you change it.

### 2. Find the first failure

Follow the symptom back to the first failing call, then to what that call needs.
Prefer the doctor, the runs and the audit trail over a guess about settings. For a
diagnosis or audit request, report cause and plan, then stop.

### 3. Repair the cause

Change one thing at a time, keep a way back, and keep tenant, role and approval.

### 4. Prove recovery

Repeat the original call the way the person made it. Check that health, runs and
audit agree and that no permission grew.

## Guardrails

- Never write a credential, a token or a secret value into a log or an answer.
- Never switch off a policy or the audit to make a check pass.
- A running process is not proof that the operation works.
- Ask a person when recovery needs new rights or cannot be undone.
