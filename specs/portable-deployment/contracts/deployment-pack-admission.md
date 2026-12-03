# Contract — ontology packs and source ingest that a deployment provisions

Provider: medulla MEDULLA-TYPED-PACKS-R012
Provider: medulla MEDULLA-TYPED-PACKS-R051
Provider: medulla MEDULLA-TYPED-PACKS-R088
Provider: medulla MEDULLA-TYPED-PACKS-R090
Provider: medulla MEDULLA-TYPED-PACKS-R103
Provider: medulla MEDULLA-TYPED-PACKS-R105
Provider: scion-sdk SCION-SOURCE-INGEST-R003
Consumer: arbora ARBORA-DEPLOY-R009.2
Consumer: arbora ARBORA-DEPLOY-R009.3
Consumer: arbora ARBORA-DEPLOY-R020
Consumer: arbora ARBORA-DEPLOY-R020.1

## Wire shape

- A deployment selection names approved ontology packs. Arbora hands each pack to the engine's admission once; the engine decides whether the pack is admitted and every pack class must extend an engine core class (`R020.1`).
- Source ingest for the single-image deployment uses the scion-sdk ingest contract; Arbora adds no external service to it (`R009.2`, `R009.3`).

## Refusal codes

- The engine's admission refusal code is served unchanged and the pack is not provisioned.

## Authoritative types

The pack manifest and admission result are the engine's generated types; the ingest request is the scion-sdk type.

## Test vectors

`tests/deployment/` holds the pack-admission and single-import cases for the rows above.
