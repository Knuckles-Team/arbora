# Seam: group approval of connector calls

Provider: medulla MEDULLA-ORCH-VOCAB-R821.15
Provider: medulla MEDULLA-ORCH-VOCAB-R821.16
Provider: medulla MEDULLA-ORCH-VOCAB-R821.7
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R943.1
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R943.2
Consumer: arbora ARBORA-OPS-R867.5
Consumer: arbora ARBORA-OPS-R945.8
Consumer: arbora ARBORA-OPS-R945.8.1
Consumer: arbora ARBORA-OPS-R945.8.2
Consumer: arbora ARBORA-OPS-R945.8.3
Consumer: arbora ARBORA-OPS-R945.8.4
Consumer: arbora ARBORA-OPS-R945.8.5
Consumer: arbora ARBORA-OPS-R945.8.6

## Wire shape

- Engine: the kind declaration fields `approver_human` and `covers_by_scope`; the params `CoverScope` of the parent; `GovernedActionPropose` with `parent_action_id` and the params `CoveredCall` of a child. The medulla side of the seam is `orchestration-vocabulary/contracts/scoped-approval.md`.
- Connector: the keys `consequences` (a list of `{value, unless?, in?}`; an absent key is unknown) and `content_arguments` (a list of argument names) in the body of each tool of the accepted pack.
- Reason map from the engine to `grant_reason`: `tool` to `tool`; `target` to `target`; `argument` to `argument`; `argument_not_listed` to `argument_not_listed`; `definition` to `tool_changed`; `count` to `count`; `not_live` to `revoked`; `GOVERNED_EXPIRED` to `expired`; `principal`, `server` and `GOVERNED_ACTION_NOT_FOUND` to `none`. `target_text` is found by arbora before it asks the engine.

## Refusal codes

- `GOVERNED_REFERENCE_INVALID`, `GOVERNED_ACTION_NOT_FOUND`, `GOVERNED_EXPIRED`: no use is counted; the call gets the preview of a single approval.
- `GOVERNED_PARAMS_INVALID`: the scope or the child has a shape that the engine does not accept; the call refuses.
- `GOVERNED_APPROVER_NOT_AUTHORIZED`: the approver is not a person with a fresh second factor or has no approver scope.
- `CONSEQUENCE_UNKNOWN`, `CONSEQUENCE_ARGUMENT_UNKNOWN`, `CONSEQUENCE_TOOL_UNKNOWN`, `CONTENT_ARGUMENT_UNKNOWN`, `CONTENT_ARGUMENT_IN_ADDRESS`: the connector does not start, so arbora never sees a faulty declaration.

## Authoritative types

`CoverScope`, `CoveredCall` and `ScopeMiss` of the engine (`crates/medulla-work-types/src/governed_action.rs`, planned); `Consequence` of the connector library (`scion_sdk/mcp/declared_effects.py`, planned).

## Test vectors

`conformance/governed-action-scope.json` of the engine (planned). Arbora runs it against the scope and the calls that it builds.
