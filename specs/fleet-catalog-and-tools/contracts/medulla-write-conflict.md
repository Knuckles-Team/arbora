# Seam: a write that lost to another writer

Provider: medulla MEDULLA-DURABLE-KERNEL-R084.4
Consumer: arbora ARBORA-FLEET-R041.17.8

Medulla refuses a commit when another writer changed the same store in between, and has then written nothing. Arbora sends the same request of a pack import again.

## Wire shape

The refusal is the typed error `WRITE_CONFLICT`. The repeated request is equal to the first one and has the same idempotency key.

## Authoritative types

- The conflict and its fields: medulla (`MEDULLA-DURABLE-KERNEL-R084.4`).
- The number of tries and the pause: arbora (`ARBORA-FLEET-R041.17.9`).

## Test vectors

- One conflict, then success: two equal requests, one import.
- A conflict at each try: the import ends with `WRITE_CONFLICT` after the last one.
- Another refusal: one request only.

## Refusal codes

- `WRITE_CONFLICT` passes through unchanged after the last try.
