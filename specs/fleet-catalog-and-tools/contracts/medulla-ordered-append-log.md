# Contract — ordered append on the engine stream log

Provider: medulla MEDULLA-DURABLE-KERNEL-R899
Provider: medulla MEDULLA-DURABLE-KERNEL-R900
Provider: medulla MEDULLA-DURABLE-KERNEL-R898
Provider: medulla MEDULLA-DURABLE-KERNEL-R102.3
Consumer: arbora ARBORA-FLEET-R160.1
Consumer: arbora ARBORA-FLEET-R160.2
Consumer: arbora ARBORA-FLEET-R160.3
Consumer: arbora ARBORA-FLEET-R160.4
Consumer: arbora ARBORA-FLEET-R160.5
Consumer: arbora ARBORA-FLEET-R160.6

## Wire shape

Arbora sends `StreamAppend { stream, expected_offset, payloads, now_ms }` and reads `{ appended, first_offset?, next_offset }`. `appended: false` becomes `EDIT_SEQ_CONFLICT` with `end_seq` equal to `next_offset`. Arbora pages `StreamRead` from the offset after the cursor until a page is empty. It sends `StreamTrim` with `offsets` after the history page is stored. Snapshots, history pages, worlds, grants and approvals are `KvGet`, `KvCas` and `KvScan` calls with `shared: true`.

## Refusal codes

`INVALID_ARGUMENT` for a value outside the engine limits. An engine without a method gives `UNAVAILABLE` at the door with the method name.

## Authoritative types

The engine owns the methods and results. Arbora holds no copy of them; the payload of a message is the `EditEntry` of `arbora/fleet/city_planet_models.py` (new) as MessagePack.

## Test vectors

`tests/deployment/test_city_planet_real_engine.py` (new) runs the seam on a real engine. `tests/fleet/test_city_planet_served.py` (new) runs it on the recorded shapes.
