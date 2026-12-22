# Fleet gateway

`arbora.fleet` owns the in-process MCP fleet gateway: child lifecycle and
resilience, remote OAuth admission, bounded discovery and health probes,
collision-free tool prefixes, and per-session dynamic loading/unloading.
`MCPMultiplexer` is the native implementation in this repository.

The catalog boundary is `FleetCatalogReader`, which joins EG's live
`RegisterServer` rows with current `AgentComponent` records and checked
content. A serving composition passes that reader to `attach_fleet_loader()`
and awaits `MCPMultiplexer.refresh_engine_catalog()` before starting children.
The reader refuses reads without a checked snapshot and never falls back to a
static config file.

## Served-loop ownership

The FastMCP server owns the only live multiplexer event loop. The colocated
Overstory runs on its own ASGI loop, so its Arbora-native inventory, call,
and resource helpers submit asynchronous operations through
`arbora.fleet.shared_multiplexer.run_on_served_multiplexer`. The submitted
coroutine is created as a task on the serving loop with the caller's checked
context; the WebUI awaits the concurrent completion and never blocks a thread
on `Future.result()`. Raw multiplexer access from a foreign loop fails closed.

<ol class="site-flow" aria-label="Fleet serving-loop ownership">
  <li class="site-flow__step"><span class="site-flow__title">Own the loop</span><span class="site-flow__body">FastMCP owns the serving loop and the only live multiplexer.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Submit safely</span><span class="site-flow__body">Overstory submits asynchronous work through the served binding.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Read one snapshot</span><span class="site-flow__body">The multiplexer consumes one checked four-family catalog generation.</span></li>
  <li class="site-flow__step"><span class="site-flow__title">Project the fleet</span><span class="site-flow__body">Tools, resources, templates, and prompts remain generation-consistent.</span></li>
</ol>

Catalog reconciliation requires the durable writer to acknowledge the
candidate's exact `catalog_generation` and `snapshot_digest` before atomic
publication. The generic MCP resource/template durability operation is absent
from the current engine contract, so refresh returns the typed
`reingestion-unreconciled` failure. It does not claim convergence or maintain
a second process-local durability store.

The gateway dashboard and Langfuse deployment doctor are consumers of this
same served authority. Widget calls discover the child's admitted schema before
delegation. The doctor proves `langfuse_observability` posture and a bounded
trace read through the child MCP tool. The release canary independently checks
the catalog declaration, launcher, and advertised tool; none of these paths
imports a connector package. Langfuse reads do not trigger a Arbora-owned
knowledge-graph ingestion side effect: durable source ingestion belongs to
scion-sdk and the medulla contract.

## A refused connector

Arbora checks the release of every connector before it reads its tools. A connector it refuses stays in the fleet
view with the reason: `fleet.servers` shows `rejected/<code>`, and `fleet.catalog.list` with `summary: true` shows
the code as `refusal`.

| Code | What it means | What to do |
|------|---------------|------------|
| `RELEASE_SOURCE_UNKNOWN` | The published wheel does not name its source repository and commit. | Install a release that does. |
| `RELEASE_INDEX_UNAVAILABLE` | The package index does not answer, or does not hold this version. | Check the version and the network; Arbora tries again. |
| `RELEASE_DIGEST_UNREPORTED` | The connector does not report its release, or its files were edited. | Install a current release again. |
| `RELEASE_DIGEST_MISMATCH` | The installed files are not the ones of the recorded release. | Install the release again. |

### Alert when connectors stop being served

After each onboarding pass Arbora publishes three gauges: `arbora_fleet_connectors_registered`,
`arbora_fleet_connectors_served` and `arbora_fleet_connectors_refused{code}`. These Prometheus rules report a
fleet that shrinks or is refused:

```yaml
groups:
  - name: arbora-fleet
    rules:
      - alert: ArboraConnectorsNoLongerServed
        expr: max(arbora_fleet_connectors_served) < max(max_over_time(arbora_fleet_connectors_served[1d]))
        for: 30m
        labels: {severity: critical}
        annotations:
          summary: "Arbora serves {{ $value }} connectors, fewer than in the last 24 hours."
          description: "Read fleet.catalog.list with summary true: each connector that is refused shows its reason."
      - alert: ArboraConnectorsRefused
        expr: max by (code) (arbora_fleet_connectors_refused) > 0
        for: 1h
        labels: {severity: warning}
        annotations:
          summary: "Arbora refuses {{ $value }} connectors with {{ $labels.code }}."
          description: "Read fleet.catalog.list with summary true for their names."
```

The 30 minutes cover a restart, where the count is 0 until the first pass ends.

## Composition invariants

The MCP composition owns `attach_fleet_loader`, installs the gateway
application port, and binds the returned multiplexer through
`arbora.fleet.shared_multiplexer`. REST and WebUI consumers therefore observe
the same lifecycle, health, OAuth, and discovery state. Co-services use only
the asynchronous submission API.

The Medulla-backed catalog reader and durable resource/template reconciliation are
explicit capability gates. Without their generated engine contracts, the
affected refresh path returns a typed failure and does not fall back to a
static catalog or process-local durability. See [Capability status](status.md).
