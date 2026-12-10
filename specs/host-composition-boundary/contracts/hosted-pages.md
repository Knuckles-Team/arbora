# Door-origin hosted pages

Seam between the door, which hosts the web frontend's app pages at its own origin, and the clients that embed them. The pages are the web frontend's; the door only serves them and lists them.

Provider: arbora ARBORA-HOST-R043
Provider: arbora ARBORA-HOST-R043.1
Provider: overstory OVERSTORY-CITYHOST-R001
Consumer: understory UNDERSTORY-SURFACES-R008
Consumer: understory UNDERSTORY-SURFACES-R010

## Wire shape

- `GET <door>/apps/city`, `<door>/apps/markets` and `<door>/apps/evidence`, with their sub-paths, answer the page; `GET <door>/assets/<file>` answers its static assets. Every response carries `Content-Security-Policy: frame-ancestors 'self'`.
- The page reads data only from the same door's `/api/v1` with the visitor's own credential.
- `surfaces.hosted.list` (scope `kg:read`) answers `{value: {items: [{surface: "city" | "markets" | "evidence", url: "<public base URL>/apps/<surface>"}]}}`, listing only the surfaces the door serves now.

## Refusal codes

- `NOT_FOUND`: the surface is not in the installed build, or the web frontend is not installed or enabled.
- `SCOPE_REQUIRED`: the caller of `surfaces.hosted.list` lacks `kg:read`.
- `UNAVAILABLE`: no public base URL is configured, so the list cannot name absolute URLs.

## Authoritative types

- `arbora/webui_host/hosted_pages.py` and `arbora/api/ops/hosted_surfaces.py` (planned by R043 and R043.1).
- `src/apps/city/routes.ts` in overstory.
- `src/lib/settings.ts` in understory.

## Test vectors

- `tests/webui_host/test_hosted_pages.py` and `tests/api/test_hosted_surfaces_ops.py`.
