# Contract — core projects for the city

Provider: arbora ARBORA-FLEET-R161
Consumer: arbora-city CITY-WORLD-R139

## Wire shape

- `fleet.city.projects` `{}` -> `{ projects: [{ project_id, title, role }], catalog_digest }`

The projects are ordered by `project_id`. `role` has at most 240 characters. `catalog_digest` is the SHA-256 of the list and changes with it.

## Refusal codes

- `PROJECT_CATALOG_INVALID`: the selector names an entry that the catalog does not hold; the answer names the entry.
- `SCOPE_REQUIRED`: the caller lacks `fleet:read`.
- `UNAVAILABLE`: the host has no catalog or the catalog has no `core-projects` selector.

## Authoritative types

The result model in `arbora/api/ops/fleet_city.py` and `CoreProject` in `arbora/fleet/coverage.py`.

## Test vectors

`tests/fleet/test_city_projects_served.py` (new) holds a fixture catalog with 13 core projects and its answer.
