---
name: graph-ingestion-and-integration
skill_type: skill
description: >-
  Bring documents, repositories, feeds, and external systems into Arbora and
  keep them synchronized. Use for source onboarding, connector selection,
  content processing, delta sync, ETL, hydration, feed handling, sharing,
  writeback, ingestion sessions, or freshness and coverage verification.
---

# Graph ingestion and integration

Bring a source into the graph so that a second run changes nothing, and prove what
arrived.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. The tables name operations by
id. Read the parameters of one with `find(op="<operation id>")` before the first
call, and use the tool its `verb` names. An operation this list does not name may
exist: search with `find(intent="...")`.

## Choose the operation

| Need | Operation |
|---|---|
| Ingest one document, URL or pack, or extract facts | `ingest.submissions.create` |
| Index one repository | `ingest.repositories.index` |
| Research the web and keep the pages | `research.web` |
| See the sources and their state | `ingest.sources.list`, `ingest.sources.status`, `retrieval.freshness` |
| Connect a new source | `ingest.sources.providers.list`, `ingest.sources.connections.create`, `ingest.sources.discover` |
| Agree how fields map to types | `ingest.sources.mapping.propose`, `ingest.sources.mapping.get`, `ingest.sources.mapping.approve` |
| See what a sync would change, then sync | `ingest.sources.sync.preview`, `ingest.sources.sync` |
| Follow, reorder or stop work | `ingest.jobs.list`, `ingest.jobs.status`, `ingest.jobs.prioritize`, `ingest.jobs.cancel`, `ingest.sources.runs.get` |
| Records that were refused | `ingest.quarantine.list` |
| A source changed its shape | `ingest.drift.list`, `ingest.drift.repair_propose`, `ingest.drift.repair_approve` |
| Query a foreign source where it is | `federation.sources.register`, `federation.sources.probe`, `federation.sources.columns` |
| Let someone else read a foreign source | `federation.sources.share`, `federation.sources.unshare` |
| Send changes back to the source | `fleet.write_back.preview`, `fleet.write_back.commit`, `write_back.proposals.list`, `write_back.proposal.approve` |
| Repeat a sync | `schedules.create` |

A connector's own tools are reached with `fleet.call`. To build a connector for a
system that has none, use the connector builder of `scion-sdk`.

## Workflow

### 1. Define the source

Record its kind, stable identifier, owner, how often it changes and what should
arrive. Credentials are given as a reference to the secret store, never as a value.

### 2. Look before you write

Discover the connection, read a small sample, and check identifiers, paging,
timestamps and how deletions show. Propose the mapping and preview the sync. For a
plan or dry run, stop here and return the mapping, the counts and the checks.

### 3. Ingest

Approve exactly the mapping you read (`ingest.sources.mapping.approve` takes its
digest), then sync. Every one of these calls needs an `idempotency_key`.

```text
ask(op="ingest.sources.sync.preview", params={"connection_id": "sample-connection"})
act(op="ingest.sources.sync", params={"source_id": "sample-source"}, idempotency_key="sync-1")
```

### 4. Verify

Follow the job to its end, compare processed, skipped and refused counts with the
sample, and read one record back. Run the same sync again: unchanged content must
be skipped.

### 5. Write back only when asked

Preview the changes, name the target records, and let a person approve. Report a
partial failure as one.

## Guardrails

- No credentials in parameters, examples, reports or stored metadata.
- Never treat an empty answer of a source as a reason to delete what is there.
- Bound pages, batches and retries.
- Approve a mapping, sync, schedule or write back only when that step was asked for.
