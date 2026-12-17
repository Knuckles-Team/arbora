# Seam: the design record read for a deploy confirmation

Provider: medulla MEDULLA-CQ-NETWORK-R001.1
Consumer: arbora ARBORA-OPS-R995

## Wire shape

The handler of `network.deploy.confirm` asks the served question of MEDULLA-CQ-NETWORK-R001.1 for one record identifier. It reads the record state, the trained export digest, the weights digest, the `export_matches` result and the device profile digest. It compares the export digest and the profile digest with the request.

## Refusal codes

`DESIGN_RECORD_NOT_FOUND` from the provider maps to `NETWORK_RECORD_NOT_FOUND`. A record in a state that cannot be confirmed maps to `NETWORK_RECORD_STATE_INVALID`.

## Authoritative types

The response types are `crates/medulla-query-types/src/network_wire.rs` in medulla (planned). The handler holds no copy of them.

## Test vectors

The served test of ARBORA-OPS-R995 replays one Proposed record and one Final record from the vectors of the provider.
