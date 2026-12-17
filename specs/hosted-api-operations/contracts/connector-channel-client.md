# Connector channel client

Seam between `ARBORA-OPS` and the connector SDK. Owner rows: `SCION-CONNECTOR-CONTROL-R962.3` and `.4` in the SDK repository, and `ARBORA-OPS-R995.2` and `.10` in this repository.

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R962.3
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R962.4
Consumer: arbora ARBORA-OPS-R995.2
Consumer: arbora ARBORA-OPS-R995.10

## Wire shape

Arbora opens one SDK channel per admitted client channel. The SDK answers a `session_id` that arbora returns in `ChannelOpen`. A resume presents the `session_id` and the last sequence number. The SDK refuses a session of another principal as `CHANNEL_RESUME_EXPIRED`. The SDK client adapter sends the kind, the workspace id and the principal. Frames carry a sequence number and a payload. The adapter resumes from a sequence number. The wire contract is `contracts/connector-channels.md` in `specs/scion-connector-control` of the SDK repository.

## Refusal codes

- `CHANNEL_KIND_UNKNOWN`: the connector did not declare the kind in its handshake.
- `CHANNEL_RESUME_EXPIRED`: the sequence number left the replay ring.
- `CHANNEL_MESSAGE_TOO_LARGE`: a frame exceeds the declared limit.
- `CHANNEL_BACKPRESSURE`: the bounded queue of 256 frames is full.
- `CHANNEL_STATE_ILLEGAL`: an event is not legal in the session state.

## Authoritative types

- The SDK `ChannelSpec` model and the channel client adapter (planned).
- `arbora/api/http/workspace_channel.py` (planned): the relay.

## Test vectors

- The SDK conformance vectors of `SCION-CONNECTOR-CONTROL-R962.4`.
- `tests/api/test_workspace_channel.py::test_channel_admission_bounds_resume_cap_and_revocation`.
