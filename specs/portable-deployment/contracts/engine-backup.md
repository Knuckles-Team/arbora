# Seam: the backup of the engine

Provider: medulla MEDULLA-DURABLE-KERNEL-R903
Provider: medulla MEDULLA-DURABLE-KERNEL-R904
Consumer: arbora ARBORA-DEPLOY-R615

## Wire shape

The request `Backup` carries a bundle name in `destination` and an optional `label`.
The answer gives a job id at once.
The result of the job gives the format version, each store with its count and digest, and the digest of the bundle.

## Refusal codes

`BACKUP_INCOMPLETE` means that a store is missing from the bundle. Such a bundle is no backup.

## Authoritative types

`Method::Backup` in `crates/medulla-protocol-types/src/protocol/method/method_03.rs`. The job answer is planned there.

## Test vectors

`tests/integration/test_production_backup.py` (planned) makes a bundle, restores it and compares the counts.
