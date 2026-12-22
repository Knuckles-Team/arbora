---
name: meristem-source-integration
skill_type: skill
description: >
  One standardized, config-complete path to connect ANY external source to the
  Arbora Knowledge Graph — OWL/RDF-natively and bidirectionally. Covers the
  whole source fleet under one model: LeanIX (EA fact sheets), Camunda + ARIS (BPMN/EPC
  processes), ServiceNow/GLPI (ITSM), Egeria (governance), GitLab/GitHub, Twenty (CRM),
  Jira/Plane, and databases. The same flow every time — configure credentials, discover
  (for sources with a queryable metamodel), mirror/ingest, sync with bite-sized deltas,
  and optionally backfeed KG-derived knowledge — through the `ingest.sources.*` and
  `fleet.write_back.*` operations. Use when the user says "connect a source to the KG",
  "ingest LeanIX/Camunda/ARIS/ServiceNow", "mirror our EA/process tools", "sync
  a source", or "backfeed to a source". Assumes a running arbora. Do NOT use to deploy
  the platform from scratch (use arbora-deployment) or for bare-host bootstrap
  (use arbora-genesis).
---

# Connect an external source to the graph

Every source follows the same five steps. Only the credentials, the connector and
whether it can take data back are different.

`arbora-genesis` and `arbora-deployment` install the platform. This skill starts when
arbora is healthy.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. This skill names operations by id.
Read the parameters of one with `find(op="<operation id>")` before the first call, and
use the tool its `verb` names.

## The steps

| Step | What happens | Operation |
|---|---|---|
| 1. Configure | The connector gets its address and credentials | the connector's own settings; `fleet.servers.register` for a server that is not listed yet |
| 2. Discover | What the source holds, and how it maps to the ontology | `ingest.sources.discover`, `ingest.sources.mapping.propose`, `ingest.sources.mapping.approve` |
| 3. Mirror | A complete first copy | `ingest.sources.sync.preview`, then `ingest.sources.sync` with `mode: full` |
| 4. Keep in step | Only what changed | `ingest.sources.sync` with `mode: delta` |
| 5. Write back | New knowledge goes to the source, after approval | `fleet.write_back.preview`, `fleet.write_back.commit` |

Use the skill for one source at a time. Give several sources to separate runs, so that
each keeps its own credentials and its own permission to write.

### 1. Configure

Put the credentials into the secret store or the connector's own settings, never into
a call. The connector's README names its variables. `ingest.sources.list` and
`fleet.status` show whether arbora sees the source.

### 2. Discover

`ingest.sources.discover` reads what the source offers. Some sources, for example an
architecture repository, have a model that can be read. Others, for example a process
or a service desk, use the fixed mapping their connector ships. Read a proposed mapping
with `ingest.sources.mapping.get` before you approve it.

### 3. Mirror

Preview first. Start the full sync and follow it with `ingest.sources.runs.get`. Then
count the new nodes by type with `query.uql`: a run without an error that wrote nothing
is not a success.

### 4. Keep in step

Run a delta twice; the second one must find almost nothing. `ingest.drift.list` shows
where the graph and the source differ. Set up a repetition with `schedules.create`.

### 5. Write back

This step is optional. The preview lists each change; nothing is written. A person reads
it and approves it, then the commit writes exactly this list. The connector must also
allow writing, which its own setting decides. Creating or retiring records in the source
is the riskiest action: try it with one record first.

## When something fails

| What you see | What to check |
|---|---|
| The source is not in the list | The connector is not registered, or its credentials are missing |
| A sync answers without data | Address, token and the rights of the account in the source |
| Every delta reads everything again | The source gives no usable time of change |
| A write back is refused | The connector's setting for writing, or the missing approval |

## Guardrails

- A sync never writes to the source. Only step 5 does.
- Never put a credential into a parameter, a log or an answer.
- Do not call the source's own interface around arbora: the graph would not know it.
- A new kind of source is a new connector, not code in arbora.
