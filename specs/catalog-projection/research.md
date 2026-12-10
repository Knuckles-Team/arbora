# ARBORA-CATALOG-PROJECTION — Research

Design research behind the plan decisions. This record is capability-based:
it names no external system and no comparator.

## Question

How should a shell user or script discover, describe, and invoke the served
catalog with the same authority and audit as every served operation, on every
platform arbora serves?

## Options considered

1. **Console surface over served operations.** A thin cross-platform client
   under the existing console root, calling the served catalog reads and the
   served invocation operation. Cost: presentation work only. Risk: none new —
   the served operations already enforce admission, governance, and audit.
2. **Filesystem projection view.** A read-only mount presenting the same
   namespace as directories and tool files. Benefit: `ls`, `grep`, and shell
   pipelines work natively. Cost: a platform-dependent runtime and mount
   lifecycle decisions. Risk: platform friction varies by operating system.
3. **Both, sequenced.** Option 1 first, option 2 as a design-gated later slice
   over one shared projection core. Benefit: the shell-native benefit lands
   everywhere immediately; the view inherits a proven core and adds only
   presentation on the platform where it is native.

## Decision

Option 1. The console surface is the delivery: it reads through the registry by
the existing find and ask operations, with no projection operation of its own.
Option 2 has no named decision and no row; its open questions stay below.

## Sub-decisions

- **Listing freshness.** Read the current catalog at query time. A snapshot or
  refresh lifecycle was rejected: it adds a staleness window and a user action
  for no benefit when the served reads are live.
- **Search backing.** The engine ranks; arbora projects. A local text-matching
  fallback was rejected: it would silently downgrade result quality and hide a
  ranking outage. The seam refuses unranked query results instead.
- **Invocation path.** Reuse the served single-tool invocation operation. A
  client-side or view-side invocation ABI was rejected: it would duplicate the
  admission, governance, and audit path this family exists to preserve.
- **Namespace stability.** Paths carry the member, kind, and name; collisions
  resolve by the member. A flat name space was rejected: two members serving one
  raw name would be ambiguous, and ambiguity at invocation time is a safety bug.
- **No projection operation.** A served `catalog.projection.list` was rejected:
  it was the served catalog list plus a path field, a second listing and a
  second route over the same reads. The client projects the served items.
- **Platform coverage.** The console surface ships on every platform because
  it is pure Python over HTTPS.

## Open questions

A filesystem view of the same namespace (option 2) is not specified. Before any
row can specify it, these questions need a named decision:

- Mount lifecycle: who mounts, unmounts and supervises the view, and on which
  platforms a native mount mechanism exists.
- Live listings: every directory listing must read the served catalog at query
  time; whether any cache is allowed, with what bound, TTL and eviction, and how
  it stays per tenant.
- Node cap: the bound on entries one view lists, and the typed refusal beyond it.
- Tool files: how a tool projects as a file (schema as a comment header, content
  digest equal to the schema fingerprint) and how executing it calls the served
  invocation operation as its only effect path; every write refuses read-only.
- Extended attributes and packaging of the view runtime.
