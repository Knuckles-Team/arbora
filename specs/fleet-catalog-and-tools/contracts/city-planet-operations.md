# Contract — city planet operations

Provider: arbora ARBORA-FLEET-R160.1
Provider: arbora ARBORA-FLEET-R160.2
Provider: arbora ARBORA-FLEET-R160.3
Provider: arbora ARBORA-FLEET-R160.4
Provider: arbora ARBORA-FLEET-R160.5
Provider: arbora ARBORA-FLEET-R160.6
Provider: arbora-city CITY-PLANET-R019.5
Consumer: arbora-city CITY-SOURCE-R014.2
Consumer: arbora-city CITY-SOURCE-R014.3
Consumer: arbora-city CITY-SOURCE-R014.7
Consumer: understory UNDERSTORY-SURFACES-R030.4
Consumer: arbora ARBORA-FLEET-R160.2

## Wire shape

`ref` is `{ world_id, body_id, recipe_version }`.

- `fleet.city.planet.policy` `{ world_id }` -> `{ world_id, world_revision, policy, free_build, player_fire, bodies, recipe_version, rights, grant? }`
- `fleet.city.planet.edits` `{ ref, after_seq, limit?: 1..1000, folded? }` -> `{ entries, next_after_seq, end_seq, world_revision }`
- `fleet.city.planet.edits.append` `{ ref, grant_id, expected_seq, entries: 1..256 }` -> `{ last_seq }`
- `fleet.city.planet.edits.trim` `{ ref, grant_id, seqs: 1..4096 }` -> `{ trimmed }`
- `fleet.city.planet.snapshots` `{ ref, brick_keys: 1..64, cursor? }` -> `{ records: [{ brick_key, last_seq, digest, bytes_b64 }], next_cursor?, world_revision }`
- `fleet.city.planet.snapshots.put` `{ ref, grant_id, records: 1..64 }` -> `{ stored, kept }`
- `fleet.city.planet.grant.open` `{ world_id, writer, actions, max_brush_m, edits_per_s, ends_at }` -> a plan, then `{ grant_id, ends_at }`
- `fleet.city.planet.grant.end` `{ world_id, grant_id }` -> `{ state, ended_at }`
- `fleet.city.planet.brush.approve` `{ ref, entry }` -> a plan, then `{ approval_id, expires_at }`
- `fleet.city.planet.world.create` `{ world_id, policy, visibility, bodies, recipe_version, members, free_build?: false, player_fire?: false }` -> a plan, then `{ world_id }`
- `fleet.city.planet.world.change` takes one form of this union -> a plan, then `{ change, hidden_entries }`. Each form also carries `world_id` and `expected_revision`, and an unknown field refuses.
  - `{ change: 'policy', policy?, visibility?, free_build?, player_fire?, members? }` with one or more of the optional fields
  - `{ change: 'recipe', recipe_version }`
  - `{ change: 'restore', body_id, to_seq }`
  - `{ change: 'reset' }`
  - `{ change: 'delete' }`

An entry is `{ seq, client_id, kind, op, params, bounds, edit_level, actor, tick, grant_id?, approval_id? }`. The city engine owns the names, the types and the limits: arbora-city CITY-PLANET-R019.5, table "Edit entry" in its data-model.md. Arbora adds `grant_id` only. An entry without `params.grid` is at most 1 KiB of JSON, and a grid at most 32 KiB of raw bytes. A brick key is 32 lowercase hexadecimal digits in requests and answers. `actor` is an opaque id. Digests are SHA-256 over the raw bytes. `world_revision` changes with every change of the world record. A reader that sees another value drops its copy and reads again.

## Refusal codes

- `PLANET_GRANT_REQUIRED`: no open grant names the caller and the action.
- `PLANET_GRANT_EXCEEDED`: the rate, or a brush of at most 32 m, is outside the grant.
- `PLANET_APPROVAL_REQUIRED`: a brush above 32 m has no valid approval.
- `PLANET_OWNER_REQUIRED`, `PLANET_RIGHT_REQUIRED`: the caller is not the owner or lacks `terraform`.
- `PLANET_TRIM_UNCOVERED`: a number to trim has no snapshot; the answer holds the lowest one and nothing is trimmed.
- `WORLD_CHANGED`: `expected_revision` is not the revision of the record.
- `PLANET_LOG_FULL`: 250000 entries are not folded.
- `PLANET_RESTORE_UNAVAILABLE`: the restore point is older than 30 days.
- `EDIT_SEQ_CONFLICT`: `expected_seq` is stale; the answer holds `end_seq`.
- `NOT_FOUND`, `INVALID_ARGUMENT`, `CONFIRMATION_REQUIRED`, `UNAVAILABLE`: as for every operation.

## Authoritative types

The parameter and result models of `arbora/api/ops/fleet_city_planet.py` (new) and `arbora/fleet/city_planet_models.py` (new).

## Test vectors

`tests/fleet/test_city_planet_served.py` (new) holds one recorded request and answer for each operation. The consumers replay the same shapes in their own suites.
