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

Option 3, CLI-first. The console surface is the delivery slice; the filesystem
view is contract-fixed here and implementation-gated behind a reviewed
amendment (R006, task T014).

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
- **Platform sequencing.** The console surface ships on every platform because
  it is pure Python over HTTPS. The view lands first where its mount mechanism
  is native (Linux), then per a later amendment; other-platform consumers use
  the console surface in the meantime.

## Open questions

None. The design-gated view slice carries the remaining questions (mount
lifecycle, cache eviction, extended attributes, packaging); its amendment
resolves them before code.
