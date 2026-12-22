# Refusal registry for the workspace operations

Seam between `ARBORA-OPS` and the connector SDK. Owner row: `SCION-CONNECTOR-CONTROL-R025.10` in the SDK repository. Arbora cites it and holds no copy of the list.

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R025.10
Consumer: arbora ARBORA-OPS-R946.1
Consumer: arbora ARBORA-OPS-R946.8

## Wire shape

The registry is one packaged document of entries `{code, owner, meaning, class}`. The full field rules are in the SDK contract of the same name. A registered refusal reaches the caller with its `class` in the error data. Arbora branches on no text.

## Refusal codes

Every code in a `Refuses:` line of `ARBORA-OPS-R946.1` to `.10` is an entry of the registry. The owner of a code is the one repository that defines it. Arbora owns `INVALID_ARGUMENT`, the `WORKSPACE_*` codes and the `FILE_*` codes. It owns the draft codes that it passes through. `CONFIGURATION_MISSING` and `CAPABILITY_ABSENT` are SDK registry codes. The registry lists their emitters.

## Authoritative types

- `scion_sdk/refusals/registry.json` and `scion_sdk/refusals/conformance.py` in the SDK repository (planned).

## Test vectors

- `python -m scion_sdk.refusals.conformance specs` reports no unregistered, duplicate or unowned code over the arbora specs.
