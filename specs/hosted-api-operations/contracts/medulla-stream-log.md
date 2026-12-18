# Seam: Stream log for the inbox

Seam between `ARBORA-OPS-R994` in this repository and Medulla. Owner rows: `MEDULLA-DURABLE-KERNEL-R850` in the medulla repository.

Provider: medulla MEDULLA-DURABLE-KERNEL-R850
Consumer: arbora ARBORA-OPS-R994

## Wire shape

The engine serves `StreamDeclare`, `StreamPublish`, `StreamRead` and `StreamCommitOffset` and has retired `TopicAppend` and `TopicRead`. The idempotency key of a send maps to the stream publish key.

## Refusal codes

- `UNAVAILABLE`: the engine refuses a stream method; the refusal names the method.

## Authoritative types

- Medulla stream request models of the client.
- `arbora/api/ops/messaging.py`: `messaging.inbox.send` and `messaging.inbox.read`.

## Test vectors

- `tests/identity/test_messaging_inbox_stream.py::test_send_then_read_round_trips_on_the_stream_log`.
