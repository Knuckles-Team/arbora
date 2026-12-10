# Activity feed and push subscriptions

Seam between the arbora per-principal activity feed and push registration and the phone client that reads the feed and registers its device.

Provider: arbora ARBORA-OPS-R990
Provider: arbora ARBORA-OPS-R990.1
Provider: arbora ARBORA-OPS-R990.2
Provider: arbora ARBORA-OPS-R990.3
Consumer: understory UNDERSTORY-SURFACES-R007

## Wire shape

- `activity.feed.list` params `{cursor?: string (<= 256), limit?: integer 1..100 = 50}`; result `{value: {items: [{kind: "task" | "elevation", subject_id: string, state: string, at_ms: integer}], next_cursor: string}}`. Items are in ascending `(at_ms, kind, subject_id)` order. Pass `next_cursor` back to read only newer changes.
- `activity.push.register` params `{endpoint: https URL (<= 2048), keys: {p256dh: base64url of 65 bytes, auth: base64url of 16 bytes}}` with an `Idempotency-Key`; result `{value: {subscription_id: 32 hex characters}}`.
- `activity.push.unregister` params `{subscription_id}` with an `Idempotency-Key`; result `{value: {removed: boolean}}`.
- A push message has no payload (RFC 8030, VAPID per RFC 8292). On receipt the client reads `activity.feed.list` with its last cursor.

## Refusal codes

- `SCOPE_REQUIRED`: the feed needs `kg:read` and `rbac:elevation-read`; registration needs `kg:write`.
- `INVALID_ARGUMENT`: a param breaks its bound, a key has the wrong length, or the cursor is malformed.
- `EGRESS_DENIED`: the endpoint host resolves to a loopback, private or link-local address.
- `LOAD_CAP_EXCEEDED`: more than 1000 owned tasks for the feed, or an eleventh subscription.
- `IDEMPOTENCY_CONFLICT`: the key was used with other params.
- `UNAVAILABLE`: a source of the feed or the engine KV methods are not served.

## Authoritative types

- `arbora/api/ops/activity.py` and `arbora/activity/push.py` (planned by R990 to R990.3).
- `src/lib/arbora/ops.ts` in understory.

## Test vectors

- `tests/api/test_activity_ops.py` and `tests/activity/test_push_notifier.py`.
