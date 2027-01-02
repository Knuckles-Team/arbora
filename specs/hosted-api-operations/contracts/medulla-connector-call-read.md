# Seam: What holds for one connector call

Seam between the invoke path of arbora and one read of the engine. Owner row: `MEDULLA-IDENTITY-R967`.

Provider: medulla MEDULLA-IDENTITY-R967
Consumer: arbora ARBORA-OPS-R036.9

## Wire shape

The caller names a person, a server, a tool and the revisions that it already knows. The answer comes from one snapshot, and each part of it carries its own revision.

## Refusal codes

- `ACCESS_DENIED` for an identity that may not read a part.
- `INVALID_ARGUMENT` for a request that does not decode.

## Authoritative types

- The identity and registry records of the engine.

## Test vectors

- The tests of `MEDULLA-IDENTITY-R967` in the medulla repository (planned).
