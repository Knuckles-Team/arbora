# ARBORA-CATALOG-PROJECTION — Data model

The projection adds one served shape and one namespace grammar. It stores
nothing: the engine owns every catalog fact, and the projection merges served
reads at query time.

## ProjectionEntry (served result shape, R002)

| Field | Type | Rule |
|---|---|---|
| `path` | string | `<member>/<kind>/<name>`; the member segment is always present, so one raw name never maps to two entries |
| `member` | string | the fleet member that serves the item |
| `kind` | string | `tool`, `prompt`, `resource`, or `skill` |
| `name` | string | the served item name, unchanged |
| `schema_fingerprint` | string or null | the catalog item's schema fingerprint when the item carries one; null otherwise |

## Listing result (R002)

| Field | Type | Rule |
|---|---|---|
| `items` | list of `ProjectionEntry` | ordered by `(member, kind, name)`; total order |
| `next_cursor` | string or null | page continuation within the served page bounds |
| `truncated` | boolean | true only when a result shape truncates; truncation is never silent |

## Bounds (R007.1, R007.2)

- Page bounds: `limit` 1..100 (default 50); `cursor` at most 1024 characters; `context_budget_tokens` 256..1,000,000 — the served fleet page bounds, reused unchanged.
- View node cap: 65,536 entries by default, aligned with the catalog scale bound of ARBORA-FLEET-R026.1.
- Cache: at most 256 entries per member by default, bounded [1, 1024]; TTL default 300 s, bounded [1, 3600]; a stale entry re-reads, a miss never fabricates.

## Identity and stability

A `path` is stable while its member, kind, and name are stable. A catalog
change appears as a new listing; the projection holds no revision of its own.
The schema fingerprint is the identity the filesystem view binds to a projected
file's content.
