# Protected-resource metadata of the operation API

Seam between the door's operation API and the clients that discover its sign-in from the door, per RFC 9728.

Provider: arbora ARBORA-IDENTITY-R030.3.1
Consumer: understory UNDERSTORY-ACCESS-R001

## Wire shape

- Request: `GET <door>/.well-known/oauth-protected-resource/api/v1`, no credential.
- Response `200`, `Content-Type: application/json`, `Cache-Control: max-age=300`: `{"resource": "<public base URL>/api/v1", "authorization_servers": ["<issuer>", ...], "scopes_supported": ["<scope>", ...], "bearer_methods_supported": ["header"]}`.
- A refused tokenless call to `/api/v1` answers `401` with `WWW-Authenticate: Bearer resource_metadata="<public base URL>/.well-known/oauth-protected-resource/api/v1"`.
- The client reads `authorization_servers[0]` and then that issuer's own discovery document.

## Refusal codes

- `NOT_FOUND`: the door has no public base URL configured, so it publishes no document; the `401` challenge is then the bare `Bearer`.

## Authoritative types

- `arbora/api/http/resource_metadata.py` (planned by ARBORA-IDENTITY-R030.3.1).
- The identity settings module of understory.

## Test vectors

- `tests/identity/test_protected_resource_metadata.py`.
