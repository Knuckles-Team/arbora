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

Option 3. The console surface ships on every platform. The mounted view is an
optional surface over the same projection core and the same served reads, on
hosts with a FUSE runtime. Neither adds a projection operation or a route.

## Sub-decisions

- **Listing freshness.** Read the current catalog at query time. A snapshot or
  refresh operation was rejected: it adds a staleness window and a user action
  for no benefit when the served reads are live. The mounted view reuses one
  census or member listing for at most 5 seconds, because the kernel asks for
  the same attributes many times per shell command. That window equals the
  kernel entry and attribute timeouts, and the clock is injected.
- **Search backing.** The engine ranks; arbora projects. A local text-matching
  fallback was rejected: it would silently downgrade result quality and hide a
  ranking outage. The seam refuses unranked query results instead.
- **Invocation path.** Reuse the served single-tool invocation operation. A
  client-side or view-side invocation ABI was rejected: it would duplicate the
  admission, governance, and audit path this family exists to preserve. A tool
  file is a launcher of `arbora tools exec`, which calls `fleet.call` only.
- **Namespace stability.** Paths carry the member, kind, and name; collisions
  resolve by the member. A flat name space was rejected: two members serving one
  raw name would be ambiguous, and ambiguity at invocation time is a safety bug.
  In the mounted view each segment escapes `%` and `/`, so a URI name stays one
  file.
- **No projection operation.** A served `catalog.projection.list` was rejected:
  it was the served catalog list plus a path field, a second listing and a
  second route over the same reads. The client projects the served items.
- **Platform coverage.** The console surface ships on every platform because
  it is pure Python over HTTPS. The mounted view needs a FUSE runtime and the
  optional binding.
- **Content digest.** The served reads carry no content digest. The
  `fleet.resources.read` value is `{uri, text, mimeType}`, and the envelope
  `meta` carries only `registry_digest`. A digest field in the served result
  was rejected here: it belongs to the fleet read contract, not to this
  family. The view computes `sha256` over the served bytes, binds it per
  listing window, exposes it as an attribute, and refuses `EIO` on a mismatch.
- **Lazy loading.** One census read lists members; each member loads on first
  use behind its own lock. An eager full listing was rejected: one slow member
  would stall the whole mount.
- **Node cap.** One census lists at most 1,000 members and one member at most
  2,000 items. Beyond that the directory refuses `EOVERFLOW`; it is never
  truncated.
- **Binding.** The SDK already declares the FUSE binding and its version in
  its `fuse` extra (`pyfuse3` under `trio`). Arbora's `fuse` extra names that
  extra and pins nothing of its own. The binding ships as source only and
  builds against the libfuse 3 headers. A host without those headers installs
  every other extra unchanged.
- **Testability.** All filesystem meaning lives in a transport-injected
  operations layer, proven without a kernel mount. The kernel adapter is
  proven over an injected binding module. The repository suite runs no real
  kernel mount: its hosts carry neither the binding nor a usable FUSE device.
  The rows bind to the operations-layer and adapter tests. A real mount, with
  slow-member, read-only and digest checks, is a manual proof on a FUSE host.
