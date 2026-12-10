# ARBORA-CATALOG-PROJECTION — Data model

The projection adds one client-side shape and one namespace grammar. It stores
nothing: the engine owns every catalog fact, and the client merges the items of
a served catalog read at query time.

## ProjectionEntry (client shape, R001.1)

| Field | Type | Rule |
|---|---|---|
| `path` | string | `<member>/<kind>/<name>`; the member segment is always present, so one raw name never maps to two entries |
| `member` | string | the fleet member that serves the item |
| `kind` | string | `tool`, `prompt`, `resource`, or `skill` |
| `name` | string | the served item name, unchanged |
| `schema_fingerprint` | string or null | the catalog item's schema fingerprint when the item carries one; null otherwise |

## Listing page (R002, R007.1)

The console lists one page of the served `fleet.catalog.list`: its `items` are
projected to `ProjectionEntry` rows ordered by `(member, kind, name)`, and its
`next_cursor`, when set, is printed as the continuation. The page bounds are the
served `FleetCatalogParams` bounds, reused unchanged.

## Identity and stability

A `path` is stable while its member, kind, and name are stable. A catalog
change appears as a new listing; the projection holds no revision of its own.

## Mounted view nodes (R008.1, R008.4)

| Path | Node | Extended attributes |
|---|---|---|
| `/` | directory `0555` | none |
| `/<member>` | directory `0555` | `user.arbora.member` |
| `/<member>/<kind>` | directory `0555` | `user.arbora.member`, `user.arbora.kind` |
| `/<member>/tool/<name>` | executable launcher `0555` | member, kind, effect, digest, and `schema_fingerprint` when served |
| `/<member>/<kind>/<name>` | read-only file `0444` | member, kind, effect, digest, and `schema_fingerprint` when served |

Each segment escapes `%` as `%25` and `/` as `%2F`, and never reads as `.` or
`..`. The `digest` is `sha256:<hex>` over the bytes the served read answered,
bound for one listing window (R008.2). The view stores nothing beyond one
census and one listing per member within that window.
